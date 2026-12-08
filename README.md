# Scraper API

One URL in, content out. You send a URL, and the service fetches the page, gets past bot checks where it can, and gives you back Markdown, text, HTML, or JSON.

- **Google Maps renders in Firefox.** Other URLs use the `curl_cffi` HTTP client.
- **Bot checks run in a sandbox.** JavaScript challenges are solved offline in Deno with happy-dom, with no file, network, or process access.
- **Site extractors** return clean JSON for Reddit threads, Amazon products, and Zillow listings.
- **Shared property records.** Google Maps, Redfin, Realtor.com, and Homes.com use the same address fields, including `address_2` and `zipcode`. The field names follow the [Rizzly Vendor API](https://rizzly.io/api/docs).
- **Proxies are optional.** The service tries a direct connection first and only then a proxy. [ProxyEmpire](#proxyempire) needs nothing more than a username and a password.

The fetch core, the renderer, and the solver come from [sharp-search](https://github.com/Belluxx/sharp-search) (MIT). See `NOTICE`.

## Status

How the supported sites are doing. Reddit, Zillow, and Amazon were last tested on 2026-12-03, and Redfin, Homes.com, and Realtor.com on 2026-12-04. All of this was tested from one US home network with no proxy, so read it as a snapshot rather than a promise.

| Site | State | Notes |
| --- | --- | --- |
| Reddit thread | Working. 3 of 3 live runs passed. | The JSON endpoint returned 403 and old.reddit served a login page, so the data came from the www page once the solver had passed its JavaScript check. That page only has the first 25 or so comments. `max_comment_requests` loads more of them. |
| Zillow listing | Working. 3 of 3 live runs passed. | One direct request. Only tested on a home that isn't for sale. |
| Amazon product | Partly working. You always get the product, but not always the price. | Amazon blocks the browser route in bursts, and the fallback finds the price on some products but not all of them. |
| Redfin home page | Working. 18 of 18 pages in the last live run. | The browser route got HTTP 202 every time, and the Slackbot route got the full page. Two requests per scrape. |
| Homes.com property page | Working. 17 of 17 pages in the last live run. | The browser route hit an Akamai bot check and Slackbot got HTTP 403. The iMessage route got the page. Three requests per scrape. |
| Realtor.com home page | Blocked. 0 of 5 scrapes. | HTTP 429 on all three routes, every time. The extractor works on the page data as a browser shows it, but the service can't fetch the page from this network. |

Zillow's tested safe rate is 10 scrapes a minute, one at a time. On 2026-12-03, 253 scrapes at that pace (about 6 seconds apart, never more than 12 in any minute, 197 of them in one 25-minute run) all came back HTTP 200, with no block and no bot check. Nothing faster and nothing in parallel has been tested, so Zillow's actual limit isn't known.

Amazon in a bit more detail:

- Amazon sometimes answers a browser request with a page that has nothing on it but a "Continue shopping" button. It comes in bursts: in one stretch 6 of 7 requests got that page, and later the same day 10 of 10 went straight through. The service doesn't click the button (see [Limits](#limits-and-non-goals)).
- When that happens the service falls back to the Slackbot user agent. Amazon sends Slackbot the real product page but strips the price block and puts "To see product details, add this item to your cart" in its place.
- The price is often still on that page, in the "Frequently bought together" widget, and the extractor reads it from there. Not every product has that widget. Of the two in-stock products tried so far, one had it and one didn't, which is too few to quote a rate.
- When there's no price and no availability, you get the rest of the product plus a warning, so you can tell a partial answer from a full one and try again later.
- A residential proxy should close most of the gap, because an incomplete answer is retried on the proxy's browser route. That hasn't been tested against a real provider yet.

## Run

```sh
cp .env.example .env
# Set API_KEY in .env. To generate one: openssl rand -hex 32
docker compose up -d
curl localhost:8080/health
```

The service won't start without `API_KEY` unless you set `ALLOW_UNAUTHENTICATED=true`.

The port is only bound to `127.0.0.1`. If other machines need to reach it, put a TLS reverse proxy such as Caddy in front and keep the API key.

## API

Everything except `GET /health` needs an `Authorization: Bearer <API_KEY>` header. Interactive docs live at `/docs`, and they need the key too.

### `POST /v1/scrape`

```sh
curl -s -X POST localhost:8080/v1/scrape \
  -H "authorization: Bearer $API_KEY" -H 'content-type: application/json' \
  -d '{"url": "https://www.zillow.com/homedetails/<slug>/<zpid>_zpid/", "formats": ["json", "markdown"]}'
```

Only `url` is required.

| Option | Values | Default | Meaning |
| --- | --- | --- | --- |
| `url` | http or https URL, up to 2048 characters | required | The page to scrape. URLs with user info (`user:pass@`) are rejected. |
| `formats` | list of `markdown`, `text`, `html`, `clean_html`, `json`, `links`, `images` | `["markdown"]` | What to return. `metadata` is always included. |
| `only_main_content` | bool | `true` | `markdown`, `text`, and `clean_html` use the `<main>` or `<article>` element when it holds more than half of the page's text. |
| `extractor` | `auto`, `generic`, `none`, `reddit`, `amazon`, `zillow`, `redfin`, `realtor`, `homes`, `google_maps` | `auto` | `auto` picks a site extractor from the URL and falls back to `generic`. `none` turns off `json` and the site-specific fetch plan. Asking for a site extractor that doesn't match the URL returns `invalid_request`. |
| `browser` | `safari`, `chrome`, `firefox` | `safari` | Browser profile for HTTP fetches. Google Maps uses Firefox with JavaScript enabled. |
| `proxy` | `auto`, `off`, `on` | from `PROXY_MODE` | See [Proxies](#proxies). `on` with no proxies configured returns `invalid_request`. |
| `proxy_country` | two-letter country code | `null` | The country of the exit IP for this scrape. It replaces `PROXYEMPIRE_COUNTRY`, and it fills `{country}` in a `PROXY_URLS` entry exactly as you wrote it. |
| `fallbacks` | bool | `FALLBACKS` | Try the link-preview user agents (Slackbot, iMessage) when the browser route fails. |
| `solve_challenges` | bool | `true` | Run JavaScript bot checks through the solver. |
| `timeout` | seconds, 1 to `MAX_TIMEOUT` | `DEFAULT_TIMEOUT` | Deadline for the whole scrape, across all routes. |
| `max_bytes` | 1024 to `MAX_BYTES` | `MAX_BYTES` | Stop reading the body here and add a warning. |
| `headers` | object | `{}` | Only `accept-language`, `cookie`, and `referer`. Anything else would break the browser fingerprint. Cookies are only sent to the host in `url`. |
| `embedded_data` | bool | `false` | Include large embedded data such as `__NEXT_DATA__` in the generic `json` output. |
| `max_comment_requests` | 0 to `MAX_COMMENT_REQUESTS` | `0` | Reddit threads only. The most extra requests the service may send to load comments the page leaves out. See [Site extractors](#site-extractors). |

A successful response (HTTP 200) only has keys for the formats you asked for:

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

- `route` is the route that produced the page. `agent` is `null` for the browser, or `slackbot` or `imessage`. `proxy` is `null` for a direct connection, `proxyempire` for the ProxyEmpire account, or `proxy-<n>` for entry `n` of `PROXY_URLS`. `challenge` is `true` if the solver had to pass a bot check. `attempts` counts HTTP fetches or one rendered Maps session.
- `links` is a list of `{"url", "text"}` and `images` is a list of `{"url", "alt"}`. URLs are absolute and deduplicated.
- `html` is the body exactly as fetched. `clean_html` is the main content with scripts, menus, and comments removed, keeping only the `href`, `src`, `alt`, `title`, `colspan`, and `rowspan` attributes.
- If a site extractor read JSON instead of a page (Reddit's JSON endpoint), `html` and `clean_html` are `null` and `warnings` says why.
- If a site extractor found nothing on any route, you get the page through the generic extractor, with a warning.
- If a site extractor only ever found incomplete data (an Amazon product with no `price` and no `availability`), you get that data, with a warning.

Errors look like this:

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
| 400 | `invalid_request` | A bad option, or a header name that isn't allowed |
| 400 | `invalid_url` | Not http or https, no host, a bad port, user info, or longer than 2048 characters |
| 401 | `unauthorized` | The API key is missing or wrong |
| 403 | `forbidden_address` | The target or a redirect resolves to an IP that isn't public |
| 422 | `blocked` | Every route ended in a bot check or a refusal |
| 422 | `http_error` | The site answered with an HTTP error that isn't a block |
| 422 | `not_text` | The content type isn't text, HTML, JSON, XML, or JavaScript |
| 422 | `too_many_redirects` | More than `MAX_REDIRECTS` redirects |
| 422 | `dns_error` | The host doesn't resolve |
| 502 | `connection_error` | The connection to the site failed on every route (refused, reset, or a TLS error) |
| 502 | `proxy_error` | Every proxy attempt failed at the proxy itself (connection error, HTTP 407) |
| 503 | `busy` | No free slot within `QUEUE_TIMEOUT`. The response has a `Retry-After` header. |
| 504 | `timeout` | The deadline passed |

`route` is `null` if the request failed before the first fetch. `not_found`, `method_not_allowed`, and `internal_error` use the same shape.

### `GET /v1/scrape`

A shortcut for curl and browsers. It takes the same options as query parameters, except that `format` is a single value and `headers` is a JSON object in one parameter. The response body is just the content:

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

The rest of the answer comes back as JSON in the `x-scrape-url`, `x-scrape-route`, and `x-scrape-warnings` response headers. Errors use the normal JSON error body.

## Site extractors

With `extractor: auto` the service picks an extractor from the URL. `json` then holds the fields below, and `markdown` and `text` are built from that data rather than from the page, because clean output beats a page full of menus. Every field is optional and can be `null`.

| Extractor | URLs | Fields |
| --- | --- | --- |
| `reddit_thread` | `reddit.com/r/<sub>/comments/<id>/...`, `/comments/<id>`, `redd.it/<id>`, share links `/r/<sub>/s/<code>` | `id`, `subreddit`, `title`, `author`, `created_utc`, `score`, `upvote_ratio`, `num_comments`, `flair`, `over_18`, `url`, `permalink`, `selftext`, `is_self`, `comments` (tree of `id`, `author`, `body`, `score`, `created_utc`, `depth`, `replies`), `more_comments` |
| `amazon_product` | `amazon.<tld>/dp/<ASIN>`, `/gp/product/<ASIN>`, `/gp/aw/d/<ASIN>`, `/<slug>/dp/<ASIN>` | `asin`, `url`, `title`, `brand`, `price` and `list_price` (`amount`, `currency`, `display`), `availability`, `rating`, `review_count`, `bullets`, `description`, `images`, `categories`, `details`, `seller` |
| `zillow_listing` | `zillow.com/homedetails/<slug>/<zpid>_zpid/` | `zpid`, `url`, `status`, `price`, `currency`, `address`, `latitude`, `longitude`, `bedrooms`, `bathrooms`, `living_area_sqft`, `lot_size`, `lot_size_unit`, `year_built`, `home_type`, `hoa_fee`, `zestimate`, `rent_zestimate`, `days_on_zillow`, `description`, `photos`, `price_history`, `tax_history`, `facts`, `broker` |
| `redfin_property` | `redfin.com/<ST>/<city>/<street>-<zip>/home/<id>`, with or without `/unit-<unit>` | The [property record](#property-records) |
| `realtor_property` | `realtor.com/realestateandhomes-detail/<address>_M<id>` | The [property record](#property-records) |
| `homes_property` | `homes.com/property/<address>/<id>/` | The [property record](#property-records) |
| `google_maps_place` | Google Maps place and address searches, including Maps share links | The [property record](#property-records) from the rendered address |
| `generic` | all other pages | `json_ld`, `open_graph`, `twitter`, `meta`, `embedded` |

Either scrape endpoint accepts a Maps URL. This request searches for a street address and returns JSON and text.

```json
{"url": "https://www.google.com/maps/search/?api=1&query=350+Fifth+Avenue%2C+New+York%2C+NY+10118", "formats": ["json", "text"]}
```

A Maps request opens a fresh headless Firefox session, waits for the place or results list, and sets `route.rendered` to `true`. The place name is in `metadata.place_name`. Text and Markdown include the displayed name and address. A page with multiple matches returns the rendered page through the generic extractor. A verification or consent page returns `blocked`. The `max_bytes` setting limits the serialized HTML. One browser runs at a time per service process within the request deadlines. The browser uses the direct connection by default and honors a required proxy with one configured session.

How each one gets its data:

- **Reddit.** Three URLs are tried in order: the JSON endpoint (`/comments/<id>.json`), the old.reddit page, and the www page. The www page puts a JavaScript check in front, which the solver passes. It only carries the first comments (about 25), and `more_comments` tells you how many are missing. Set `max_comment_requests` to load more (see below).
- **Amazon.** The service fetches `https://<host>/dp/<ASIN>`, which drops tracking parameters. A page with no `#productTitle` is treated as a block. That covers CAPTCHA pages and both versions of the "Continue shopping" page. When Amazon strips the price block, as it does for link-preview agents, the extractor reads `price` and `availability` from the card for the same ASIN in "Frequently bought together", if the page has one. A product with neither `price` nor `availability` counts as incomplete (see [How a scrape works](#how-a-scrape-works)).
- **Zillow.** The data sits in `<script id="__NEXT_DATA__">`. The extractor walks the whole tree looking for the object with the zpid from the URL, so it survives Zillow moving things around. For a home that isn't for sale, `price` is Zillow's estimate.
- **Redfin.** The page embeds the answers to its own API calls in a script that sets `__reactServerState.InitialContext`. The extractor reads them by the end of their path (`/aboveTheFold`, `/belowTheFold`, `/mainHouseInfoPanelInfo`, `/avm`), since the version in the path changes.
- **Realtor.com.** The data sits in `<script id="__NEXT_DATA__">`, in the object whose `property_id` matches the `M<id>` at the end of the URL.
- **Homes.com.** The address and the main facts come from the page's schema.org data. Everything else is only in the markup: the status pill, the exact bathroom count, the county in the breadcrumbs, the "Property History" table, and the estimate.
- The three property extractors fall back to the page's schema.org `RealEstateListing` when the richer data isn't there, which still gives the address, beds, baths, size, year, and (for a listing) the price.

### Property records

Redfin, Realtor.com, and Homes.com describe the same home in three vocabularies. Their extractors and Google Maps return the same property record. Its field names and value formats follow the [Rizzly Vendor API](https://rizzly.io/api/docs) field reference, so a record can go into a Ping without renaming anything. Every field is always present and is `null` when the page doesn't give the fact.

```json
{
  "address": "1 Example Ln",
  "address_2": "Unit 105",
  "city": "Huntington Beach",
  "state": "CA",
  "zipcode": "92649",
  "county": "Orange",
  "property_type": "condo",
  "sqft": 733,
  "year_built": 1983,
  "bed": 1,
  "bath": 1.5,
  "listing_status": true,
  "property_value": 556453,
  "property_value_source": "online",
  "asking_price": 559900,
  "owned_years": 11,
  "custom_data": {"site": "redfin", "url": "https://www.redfin.com/CA/...", "property_id": "1234567", "status": "for_sale", "...": "..."},
  "original_data": {"address": "1 Example Lane #105", "county": "Orange County", "property_type": "Condo/Co-op", "listing_status": "Active"}
}
```

| Field | Format | Where it comes from |
| --- | --- | --- |
| `address` | street line, no unit | The street suffix is written the USPS way, so Homes.com's "116 Knob Creek" and Redfin's "116 Knob Crk" both come out as `116 Knob Crk`. On Redfin the line is built from Redfin's own record of the home, because an agent's listing often drops the suffix ("17342 Wild Rose") or puts the unit in the house number ("4682-B103 Warner Ave"). |
| `address_2` | `Unit 105`, `Ste 200`, `Lot 12` | `#105` (Redfin), `Apt 105` (Realtor.com), and `Unit 105` (Homes.com) all become `Unit 105`. |
| `city` | text | |
| `state` | 2 uppercase letters | A full state name is converted. |
| `zipcode` | 5 digits | A ZIP+4 loses its last part. |
| `county` | name without "County" or "Parish" | |
| `property_type` | a Rizzly value: `single family`, `condo`, `townhouse`, `duplex`, `triplex`, `quadruplex`, `5+ unit`, `mobile - owned land`, `mobile - rented land`, `land`, `agricultural`, `commercial`, `industrial`, `office` | Mapped from the site's wording. A multi-family home needs a unit count to become `duplex`, `triplex`, or `quadruplex`. A mobile home is on rented land when the listing states a land lease or the home has a unit number, as homes in a park do. Wording that maps to nothing gives `null`. |
| `sqft` | integer above 0 | Living area. |
| `year_built` | integer | |
| `bed` | integer above 0 | A studio's 0 gives `null`, as Rizzly requires more than 0. |
| `bath` | number, a half bath is 0.5 | Homes.com rounds this to a whole number in its schema.org data (5.5 becomes 6, 6.5 becomes 6), so it's read from the line under the address. |
| `listing_status` | boolean | `true` when the home is for sale, under contract, or coming soon. `false` when it's sold, off the market, or a rental. |
| `property_value` | whole US dollars | The site's own estimate: the Redfin Estimate, Realtor.com's best estimate, or Homes.com's estimated value. Homes.com shows none for a home that's on the market. |
| `property_value_source` | `online` | Set whenever `property_value` is. |
| `asking_price` | whole US dollars | The list price, only while `listing_status` is `true`. A sold home's price goes to `custom_data.last_sold_price`. |
| `owned_years` | integer | Full years since the last recorded sale, on the day of the scrape. |

`custom_data` holds what Rizzly has no field for, under shared field names: `site` (`redfin`, `realtor`, `homes`, or `google_maps`), `url`, `property_id`, `status` (`for_sale`, `pending`, `coming_soon`, `sold`, `off_market`, or `for_rent`), `latitude`, `longitude`, `lot_sqft`, `stories`, `hoa_fee` (per month), `price_per_sqft`, `last_sold_date`, `last_sold_price`, `listed_date`, `days_on_market`, `rent_estimate`, `tax_year`, `tax_paid`, `tax_assessed_value`, `apn`, `county_fips`, `mls_id`, `mls_name`, `agent_name`, `broker_name`, `description`, and `photos`. Dates are `YYYY-MM-DD`.

`original_data` holds the site's own wording behind a mapped field, keyed by that field's name, whenever the wording isn't the value. That's how Rizzly uses `original_data` too. It also keeps a number the record couldn't hold, such as 0 bedrooms.

Google Maps reads the address row of a single place. The shared normalizer splits units into `address_2` and preserves leading zeroes in `zipcode`. If the displayed address cannot be split into US property fields, `original_data.address` preserves its wording. Property and listing facts that Maps does not supply stay `null`.

The seller's side of a Rizzly lead (`first_name`, `phone`, `owner`, `timeframe`, and so on) isn't on a property page, so the record doesn't have those fields. For a condo and for a home in a park, `custom_data.lot_sqft` is the lot of the whole complex, because that's what the sites report.

### More Reddit comments

The www page loads the comments it leaves out when a reader opens "more replies". With `max_comment_requests` above 0, the service sends those same requests, on the session that loaded the page:

- Each "more replies" element on the page is one `POST` to `/svc/shreddit/more-comments/...`, with the element's cursor and the session's `csrf_token` cookie. No login and no API key.
- Replies below a certain depth aren't served that way. The page links to the comment's own page instead, and the service fetches that page with a `GET`.
- Requests go out in page order, so the replies to the top comments come first. An answer can hold more "more replies" elements, and those go to the back of the queue.
- New comments are attached to their parent by ID. `more_comments` is counted again at the end, and `route.attempts` includes the extra requests.
- The service waits 0.25 seconds between two of these requests. It stops at the first one that fails and gives you what it has, with a warning. The same goes for the deadline, so raise `timeout` for a large thread.
- It only works on the www page. If the thread came from the JSON endpoint or old.reddit, you get a warning and no extra requests.

One live thread on 2026-12-03, with 225 comments by Reddit's count:

| `max_comment_requests` | Requests sent | Comments | Deepest reply | Time |
| --- | --- | --- | --- | --- |
| `0` | 3 | 25 | depth 1 | 1.5 s |
| `10` | 13 | 69 | depth 3 | 6.0 s |
| `100` | 46 | 208 | depth 12 | 23.4 s |

The first 3 requests are the three URLs of the fetch plan. The last run stopped at 43 comment requests because nothing was left to load. The 17 comments it didn't reach weren't looked into. Reddit's count can include comments it no longer shows.

### Notes from live testing

What Amazon actually sent on 2026-12-03, mostly for `https://www.amazon.com/dp/B099F558S1`:

- **Browser routes during a block (7 requests):** 1 product page, 5 short "Continue shopping" pages (HTTP 200, 3.8 KB), and 1 redirect to `/checkpoint/continue`, which is the same button wrapped in the full site header (288 KB).
- **Browser route later that day (10 requests):** 10 product pages.
- **Slackbot (7 requests, 3 products):** a product page every time. On the in-stock products the price block was always stripped. All 4 pages for the test product had the price in "Frequently bought together", and it matched the browser page. A second product had no such widget, so no price. A third was "Currently unavailable." on both routes.
- **iMessage (2 requests):** a product page with no price anywhere and no rating. That's why the service skips iMessage once Slackbot has come back incomplete.

What the three property sites sent on 2026-12-04, with 6 seconds between requests:

- **Redfin (about 45 home pages).** Every browser request for a home page got HTTP 202, which the service counts as a bot check. Every Slackbot request got the full page (1.0 to 1.3 MB), with nothing held back. A ZIP code page (`/zipcode/<zip>`) loaded on the browser route once and on the Slackbot route twice.
- **Homes.com (about 45 property pages).** The browser route ended in an Akamai bot check and Slackbot in HTTP 403, every time. The iMessage route got the page (0.13 to 0.3 MB) every time.
- **Realtor.com (5 scrapes).** HTTP 429 on the browser, Slackbot, and iMessage routes. The same pages opened normally in a desktop browser on the same network.
- **Same home, two sites.** In the last run, 17 homes were scraped on both Redfin and Homes.com. For 13 of them every mapped field matched, leaving aside each site's own estimate. The other 4 are differences in the sites' data, not in the mapping: 2 new builds where Homes.com has no year built and a slightly different price, 1 condo that Redfin lists without its unit number, and 1 where Homes.com writes the unit inside the street line with no marker ("4682 B103 Warner Ave").
- **Same home, three sites.** For 2 homes the Realtor.com record was built from the page data a browser showed and compared by hand with the other two. All mapped fields matched except the estimates, and for one condo the last sale, where Realtor.com has an older sale on record than the other two.
- **Against Zillow.** 9 of the homes are in a list scraped from Zillow two days earlier. Beds, living area, year built, and list price matched. Baths didn't, because Zillow counts a half bath as 1 (7 baths where the record says 6.5).
- **What live testing changed.** Three rules in the property record exist because the first live runs disagreed: the USPS street suffix, building Redfin's street line from its own record, and reading Homes.com's bathrooms from the markup. A Homes.com page that says "Not listed for sale" was also being read as for sale, which is fixed and has a saved page in the tests.

### What hasn't been tested

- Proxy routes against a real provider. The proxy tests run against a local CONNECT proxy. That goes for ProxyEmpire too: the usernames the service builds follow ProxyEmpire's [connection reference](https://proxyempire.io/docs/connection-reference/) as it stood on 2026-12-07, and the tests check them against the examples there, but none of them has been sent to the real gateway.
- Amazon's Slackbot fallback through the HTTP API during a real block. In the most recent 3 runs of `make live`, Amazon didn't block the browser route, so the fallback never kicked in. It has been run on live pages with the browser route blocked on purpose, and it runs in `make test` against saved pages.
- The solver on a live Anubis page (`https://lore.kernel.org/lkml/`), and the `make bots` benchmark. The solver did pass Reddit's JavaScript check live, and it passes a saved copy of that check in `make test`.
- The Reddit extractor against live responses from the JSON endpoint and old.reddit. Those tests use pages written by hand from the documented structure.
- `max_comment_requests` on more than a few threads, or on a very large one. It has run live on one thread of 225 comments and, for a handful of requests, on one of 22,715. How many of these requests Reddit allows before it rate-limits isn't known.
- The Zillow extractor on a home that's for sale (with a price history), and on a block page.
- Amazon domains other than `amazon.com`. Their price formats are tested, but not against live pages.
- The Realtor.com extractor against a page fetched by the service. Realtor.com blocked every route, so its tests use the data of two live pages as a browser showed them, cut down to the fields the extractor reads.
- Property pages outside Orange County, California. Every Redfin and Homes.com page tested so far is from there, so county names without "County" (Louisiana parishes, Alaska boroughs, Virginia's independent cities) haven't come up.
- Rentals, land, and multi-family homes on the three property sites. Their type mapping is tested with each site's wording, not with live pages.
- A Redfin page for a sold home, and Redfin's `Pending` status. Both are tested with data written by hand in Redfin's structure.
- Finding a home's page from its address. See [Limits](#limits-and-non-goals).

## How a scrape works

A route is a pairing of who the service pretends to be (a browser, or a link-preview agent) and how it connects (directly, or through one proxy session). Routes are tried in this order until one returns a usable page or the deadline runs out:

1. Direct, as a browser, with the solver on.
2. Direct, as each link-preview agent (only when `fallbacks` is on). Some sites serve full HTML to Slack and iMessage link previews.
3. Through a proxy session, as a browser, with the solver on.
4. Through the same proxy session, as each link-preview agent.
5. Steps 3 and 4 again on a fresh proxy session, up to `PROXY_RETRIES` sessions in total.

A route fails if the page is blocked or the site extractor finds nothing. A response counts as blocked when:

- The status is 202, 401, 403, 405, 429, or 503.
- The body carries the signature of a known bot check: Anubis, Akamai, PerimeterX, DataDome, Cloudflare, Amazon, or Reddit. Most signatures only count on pages with very little text, since a normal page can quote the same words.
- The page has scripts, under 1000 characters of text, and fewer than 10 links. This is a soft block: the service moves on to the next route but holds on to the page.

Incomplete data is handled differently. If a site extractor returns data but flags it as incomplete (an Amazon product with no `price` and no `availability`), the service keeps it and carries on to the next routes in case one does better. Once a link-preview agent has come back incomplete, the other link-preview agents are skipped, because only a browser route can do better.

If no route is a clear success, you get the best page that wasn't blocked, with a warning. That's the incomplete data with the most fields filled in, or failing that the longest page. A small page with a script on it (`https://example.com/`, say) also gets that warning, after 3 attempts. Set `fallbacks: false` to stop after the first attempt.

After a clear success, a site extractor can send follow-up requests on the same session and route to load more data. Today that's only `max_comment_requests` for Reddit. Each follow-up counts as an attempt, shares the deadline of the scrape, and can only go to the site the page came from.

An HTML page with scripts and no text is treated as a JavaScript bot check. The solver runs its scripts offline and reports the first navigation they trigger. The service only follows that navigation if it stays on the same scheme, host, and port, and it does so on the same session. A route gets at most 2 solver rounds.

## Proxies

There are two ways to give the service a proxy: a [ProxyEmpire](#proxyempire) login, or a list of proxy URLs from [any other provider](#other-providers). You can set both, and then they share one pool and take turns.

`PROXY_MODE` decides when a proxy is used. It's `off`, `auto` (direct first, then proxy), or `always` (proxy only), and it defaults to `auto` as soon as a proxy is configured. The `proxy` request option overrides it for a single request.

### ProxyEmpire

```sh
# .env
PROXYEMPIRE_USERNAME=r_0123456789
PROXYEMPIRE_PASSWORD=your-proxy-password
```

That's a complete setup for a rotating residential or rotating mobile plan. Both values are on the ProxyEmpire dashboard, and each proxy type has a login of its own. With just those two lines:

- The gateway is `v2.proxyempire.io:5000`, over HTTP.
- **Every scrape gets a new exit IP.** The service puts a fresh session ID in the username for each proxy session, so the redirects, the solver's follow-up request, and the cookies of one scrape all leave from the same IP, and the next scrape leaves from a different one. So does a retry: a scrape that fails on its first IP tries again on a second (`PROXY_RETRIES`).
- `PROXY_MODE` is `auto`, so a scrape only goes through ProxyEmpire when the direct routes fail. ProxyEmpire bills by the GB, and this keeps the bill down. Set `PROXY_MODE=always` to send everything through it.
- `route.proxy` in responses and logs reads `proxyempire`.

To see it work, ask for your exit IP a few times. The `ip` should be different on every call:

```sh
curl -s "localhost:8080/v1/scrape?url=https://ipinfo.io/json&format=text&proxy=on" -H "authorization: Bearer $API_KEY"
```

#### Rotation

| `PROXYEMPIRE_ROTATION` | What you get |
| --- | --- |
| `request` (default) | A new exit IP for every scrape, kept for the whole of that scrape. |
| `connection` | No session ID at all, so ProxyEmpire picks a new IP for every connection, and one scrape can leave from several IPs. Bot-check cookies are tied to the IP that earned them, so the solver works worse this way. |
| `sticky` | Scrapes share exit IPs. The service keeps `PROXYEMPIRE_SESSIONS` sessions (1 by default) and hands them out in turn. A session is swapped for a new one when it fails at the proxy or when a site blocks its browser route, so a burned IP doesn't get reused. |

With `sticky`, a session keeps its IP until ProxyEmpire's device goes offline. `PROXYEMPIRE_SESSION_TTL` puts a timer on it: after that many minutes (1 to 120) ProxyEmpire moves the session to a new IP.

#### Settings

Only the first two are required.

| Variable | Default | Meaning |
| --- | --- | --- |
| `PROXYEMPIRE_USERNAME` | none | The proxy username, on its own. Leave off parameters like `-country-us` or `-sid-a1b2c3d4`: the service adds them, and it won't start if they're already there. |
| `PROXYEMPIRE_PASSWORD` | none | The proxy password. |
| `PROXYEMPIRE_TYPE` | `residential` | Which ProxyEmpire product the login belongs to. See [Proxy types](#proxy-types). |
| `PROXYEMPIRE_SERVER` | the gateway of the type | `host` or `host:port`. A scheme in front (`socks5h://host:port`) sets the protocol too. |
| `PROXYEMPIRE_PROTOCOL` | `http` | `http`, `socks5` (the service resolves the site's name), or `socks5h` (ProxyEmpire resolves it). |
| `PROXYEMPIRE_ROTATION` | `request` | `request`, `connection`, or `sticky`. See [Rotation](#rotation). |
| `PROXYEMPIRE_SESSIONS` | `1` | Only with `sticky`: how many sessions, and so how many exit IPs, are in use at once. |
| `PROXYEMPIRE_SESSION_TTL` | none | Only with `sticky`: minutes, 1 to 120, until ProxyEmpire changes a session's IP. |
| `PROXYEMPIRE_COUNTRY` | none | Two-letter country code, such as `us`. |
| `PROXYEMPIRE_REGION` | none | State or region, such as `california`. |
| `PROXYEMPIRE_CITY` | none | City, such as `los angeles`. |
| `PROXYEMPIRE_ISP` | none | ISP, or the carrier on a mobile plan, such as `at&t internet`. |
| `PROXYEMPIRE_ASN` | none | Network number, such as `7922`. An ASN picks its country by itself. |
| `PROXYEMPIRE_ZIP` | none | ZIP or postal code. Needs `PROXYEMPIRE_COUNTRY`. |
| `PROXYEMPIRE_OS` | none | The device behind the exit IP: `windows`, `macos`, `linux`, or `android`. |

Write location values the way ProxyEmpire's Connection Builder shows them. Case and spaces are taken care of: `Los Angeles` goes out as `los+angeles`.

A request's `proxy_country` replaces `PROXYEMPIRE_COUNTRY` for that one scrape. If it names a different country, the region, city, ISP, ASN, and ZIP are left out as well, because they belong to the configured country. `PROXYEMPIRE_OS` stays.

#### Proxy types

| `PROXYEMPIRE_TYPE` | ProxyEmpire product | Default server | Location settings | Rotation |
| --- | --- | --- | --- | --- |
| `residential` | Rotating Residential | `v2.proxyempire.io:5000` | all | all three |
| `mobile` | Rotating Mobile | `v2.proxyempire.io:5000` | all | all three |
| `datacenter` | Rotating Datacenter | `datacenter.proxyempire.io:9000` | country | all three |
| `unlimited` | Unlimited Residential | `unlimited.proxyempire.io:5000` | country | all three, without `PROXYEMPIRE_SESSION_TTL` |
| `static` | ISP Proxies (Static Residential) | `static.proxyempire.io:9000` | none | none: one login is one fixed IP |
| `dedicated_mobile` | Dedicated Mobile | `mobdedi.proxyempire.io:9000` | none | none: you change the IP from the dashboard |

- A setting the type can't use stops the service at start with a message that names it, rather than being quietly ignored. So does a `PROXYEMPIRE_` variable the service doesn't know, which is usually a typo. To switch ProxyEmpire off, empty the username and the password. The other settings can stay.
- The datacenter gateway calls the United Kingdom `uk`. The service turns `gb` into `uk` for that type and sends the code as you wrote it for the others.
- A `static` login is one IP. If you have several, give one of them here and list the rest in `PROXY_URLS`.
- When ProxyEmpire refuses the login (HTTP 407), the `proxy_error` message says which settings to check. A 403 or 502 from the gateway means the login was fine and ProxyEmpire didn't reach the site. It only opens ports 80 and 443 by default.

### Other providers

```sh
# .env
PROXY_URLS=http://user-session-{session}:password@gate.provider.example:7000
PROXY_MODE=auto
```

- `PROXY_URLS` is a comma-separated list. Supported schemes are `http`, `https`, `socks5`, and `socks5h`. Entries are used round-robin.
- `{session}` is replaced with a fresh random ID (8 hex characters) for each proxy session. Most residential providers read a session ID out of the username to keep you on one exit IP.
- `{country}` is replaced with the request's `proxy_country`. Entries containing `{country}` are only used for requests that set it.

### Rules for every proxy

A few rules the service sticks to:

- Requests can't supply their own proxy URL. curl connects to proxies without the public-IP check, so a caller-supplied proxy would be a way into internal addresses.
- One route, one exit IP. Redirects, the solver's follow-up request, and cookies all stay on the same proxy session, because bot-check cookies are tied to the IP that earned them. (`PROXYEMPIRE_ROTATION=connection` gives that up on purpose.)
- Tunnel proxies only. curl uses `CONNECT` for every target, so the TLS handshake is end to end and the site sees the browser fingerprint. "Unblocker" products that terminate TLS themselves are out of scope, and certificate checks are never turned off.
- The target still has to resolve to a public IP on a proxy route. That's only a first filter there, since the proxy resolves the host again.
- Logs and responses only ever show `proxyempire` or `proxy-<n>`, never the proxy URL, the username, or the password.
- A failure at the proxy itself (connection error, HTTP 407, a closed tunnel) isn't treated as a site block. The service moves to the next session, and if they all fail that way the answer is `proxy_error`.

Worth knowing:

- Sites judge you by IP. A home connection scores better than a cloud server, and data-center IPs score worst. Zillow (PerimeterX) and Amazon block them often. Residential proxies are the usual fix, and providers bill per GB.
- On Amazon, price and availability depend on the region of the exit IP.

## Configuration

| Variable | Default | Meaning |
| --- | --- | --- |
| `API_KEY` | none | Required, unless `ALLOW_UNAUTHENTICATED=true` |
| `ALLOW_UNAUTHENTICATED` | `false` | For local use only |
| `MAX_CONCURRENCY` | `4` | Scrapes running at once |
| `QUEUE_TIMEOUT` | `10` | Seconds to wait for a free slot before answering `busy` |
| `DEFAULT_TIMEOUT` | `30` | Seconds |
| `MAX_TIMEOUT` | `90` | Seconds |
| `MAX_BYTES` | `10485760` | Body limit in bytes |
| `MAX_REDIRECTS` | `5` | |
| `MAX_COMMENT_REQUESTS` | `100` | The largest `max_comment_requests` a request can ask for. `0` turns the option off. |
| `FALLBACKS` | `true` | Default for the `fallbacks` option |
| `CHALLENGE_SECONDS` | `10` | Solver timeout |
| `CHALLENGE_KB` | `786432` | Solver memory limit (`ulimit -d`) |
| `PROXYEMPIRE_USERNAME`, `PROXYEMPIRE_PASSWORD` | none | A ProxyEmpire login. See [ProxyEmpire](#proxyempire) for these and the 13 optional `PROXYEMPIRE_` settings. |
| `PROXY_URLS` | empty | See [Other providers](#other-providers) |
| `PROXY_MODE` | `auto` if a proxy is set, else `off` | See [Proxies](#proxies) |
| `PROXY_RETRIES` | `2` | Proxy sessions per scrape |
| `LOG_LEVEL` | `info` | `debug` also writes one line per attempt |

### Memory

Measured in the image on 2026-12-03:

- Idle: about 60 MB.
- One scrape of a 1.2 MB page with every format: about 15 MB on top.
- One solver run on Reddit's JavaScript check: 86 MB. `CHALLENGE_KB` caps a solver run at 768 MB of data.

The pages in the live test ranged from 0.4 MB (Zillow) to 1.7 MB (Amazon), so the 10 MB default for `MAX_BYTES` leaves plenty of headroom. With `MAX_CONCURRENCY=4`, the 1 GB `mem_limit` in `compose.yaml` is enough for pages like these. If you raise `MAX_CONCURRENCY` or scrape pages close to 10 MB, measure again and raise `mem_limit`. To handle more load, run more containers, since each one is a single worker process.

## Logs

One JSON line per scrape goes to stdout:

```json
{"time": "2026-12-03T03:18:32.687Z", "level": "info", "event": "scrape", "request_id": "2220b8f41e2d4c91", "host": "www.zillow.com", "path": "/homedetails/...", "status": 200, "error": null, "route": {"browser": "safari", "agent": null, "proxy": null, "challenge": false, "attempts": 1}, "attempts": 1, "elapsed_ms": 524, "bytes": 400566, "warnings": []}
```

The line has the host and path but not the query string, since query strings can carry tokens. Page content, cookies, API keys, and proxy URLs never make it into the log. Every response carries the same `request_id` in its `x-request-id` header.

## Security

- An API key on every route except `/health`, compared in constant time. No CORS headers, so a page in someone's browser can't call the service.
- Only public IPs are reachable. The host is resolved for every request and every redirect, and anything that isn't a global address is rejected: private ranges, loopback, link-local, cloud metadata addresses, and their IPv4-mapped and NAT64 forms.
- On a direct route curl is pinned to the IP that was checked (`CURLOPT_RESOLVE`), so it never does its own DNS lookup. That shuts out DNS rebinding. The service also compares the address curl actually reached against the checked one.
- The URL is handed to curl in one fixed form, so two URL parsers can't disagree about the host.
- On HTTP routes the solver runs bot-check scripts in Deno with a time limit, a memory limit, and permissions for two environment variables. Solver navigations stay on the same origin.
- The Maps browser connects through a local HTTPS tunnel that checks and pins public IPs for Maps and its asset hosts. Firefox verifies the destination's TLS certificate.
- Request headers go through an allowlist, and URLs with user info are rejected.
- Follow-up requests take their addresses from the page, so they're limited to the page's own origin and to two fixed path shapes. They go through the same IP checks as any other request.
- The container runs as a non-root user on a read-only file system, with `/tmp` on tmpfs, no capabilities, `no-new-privileges`, and a memory limit.

## Tests

```sh
make test    # offline tests, in the image with no network
make live    # live acceptance test on the six targets
make realty  # one home on Redfin, Realtor.com, and Homes.com, side by side
make bots    # benchmark on 64 pages behind bot detection
```

- `make test` builds the `test` stage of the `Dockerfile` and runs the suite with `--network none`. The tests use a local stand-in website, a local CONNECT proxy, and browser responses served from fixtures.
- `make live` needs a running container and pages that exist today. A site whose variable isn't set is skipped:

  ```sh
  LIVE_REDDIT_URL=https://www.reddit.com/r/<sub>/comments/<id>/<slug>/ \
  LIVE_ZILLOW_URL=https://www.zillow.com/homedetails/<slug>/<zpid>_zpid/ \
  LIVE_AMAZON_URL=https://www.amazon.com/dp/<ASIN> \
  LIVE_REDFIN_URL=https://www.redfin.com/<ST>/<city>/<street>-<zip>/home/<id> \
  LIVE_REALTOR_URL=https://www.realtor.com/realestateandhomes-detail/<address>_M<id> \
  LIVE_HOMES_URL=https://www.homes.com/property/<address>/<id>/ make live
  ```

  It runs once with `proxy=off` and once with `proxy=on`, and prints the route behind each pass.
- `make realty` scrapes the pages of one home on the property sites and prints the mapped fields side by side, with a `!` on every field where the sites disagree. A disagreement isn't always the extractor's fault, since two sites can hold different numbers for the same home. It fails when a page gives no record.

  ```sh
  make realty URLS="https://www.redfin.com/<...>/home/<id> https://www.homes.com/property/<address>/<id>/"
  make realty FILE=homes.txt    # one home per line: its URLs, separated by spaces
  ```

  It waits 6 seconds between requests (`REALTY_PAUSE`).
- `make bots` scrapes the 64 pages of the sharp-search benchmark through the service and prints a score. sharp-search scored 42/64 on its author's network. Scores move with the network and the day. It hasn't been run for this README.
- `python -m tests.capture <url> <name> [route]` saves a live page into `tests/fixtures/` for `tests/test_extract.py`. The route is `safari` (the default), `chrome`, `firefox`, `slackbot`, or `imessage`. Don't commit a page from a logged-in session, and check anything you save for details about your own network. Amazon pages carry your delivery city and ZIP code in several places, and the `/checkpoint/continue` page has a token. The Amazon fixtures in this repo have placeholders instead.

`tests/test_extract.py` and `tests/test_realty.py` say which of their pages are live captures and which were written by hand. The Redfin and Homes.com pages are live. The Realtor.com data isn't a capture, since the service couldn't fetch one. There's no live capture of Reddit's JSON answer or of old.reddit: on the day of testing the first returned 403 and the second served a login page.

## Limits and non-goals

- **Page rendering.** Google Maps uses a JavaScript browser. Other sites use the initial HTTP response and their site extractor when available.
- **No interaction.** No screenshots, clicks, logins, or CAPTCHA solving. That rules out PerimeterX "Press & Hold", image CAPTCHAs, and Amazon's "Continue shopping" button.
- **No search, crawling, or job queue.** Ideas for later: `POST /v1/batch`, a cache with a `max_age` option, and webhooks.
- **No guarantees.** Results depend on your IP and change over time. Site markup changes often. When an extractor returns `null` for a field you can see on the page, capture the page and update the extractor.
- **Reddit.** Reddit rate-limits requests that aren't logged in, and the service never retries in a loop. `max_comment_requests` multiplies the requests of one scrape, and it uses an endpoint Reddit doesn't document and can change. For heavy use Reddit's OAuth API is the stable route, and it's out of scope here.
- **Amazon.** See [Status](#status) for the "Continue shopping" block and the price gap. Separately, Amazon doesn't send the lower part of a product page (the full description and the "Product information" table) to clients without JavaScript, so `details` comes from the overview table near the title and `description` is `null`.
- **Property sites.** The service takes the URL of a home's page, not its address. Each of the three sites turns an address into a page through a search endpoint of its own, and none of them has been tried. A Redfin URL needs its home ID, a Realtor.com URL its `M<id>`, and a Homes.com URL its ID: Realtor.com answers a URL without the ID with "page not found". Realtor.com blocks every route today (see [Status](#status)).
- **Responsible use.** You're responsible for each site's terms of service and robots rules, and for how fast you send requests.

## License

MIT. See `LICENSE`, and `NOTICE` for the sharp-search notice.
