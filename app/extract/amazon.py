"""Amazon product page: title, price, rating, bullets, images, and details.

Amazon changes its markup often. Each field has a list of candidates, and the first value that is
not empty wins. Every field is optional except the title: a page without #productTitle is not a
product page (for example a CAPTCHA page, or a page with only a "continue shopping" button).

Amazon sends a link-preview agent a product page without the price block. In its place, the page
says "To see product details, add this item to your cart". The page that Slackbot gets still has
the price and the stock text of the product in "Frequently bought together": see bundle_card().
A page without the two is incomplete: see incomplete().
"""

import json
import re
from urllib.parse import urlsplit

from .dom import clean, first, has, plain
from .dom import text as find_text

NAME = "amazon_product"

# Domain ending -> (currency, the decimal mark is a comma).
MARKETS = {
    "com": ("USD", False), "co.uk": ("GBP", False), "ca": ("CAD", False), "com.au": ("AUD", False), "in": ("INR", False),
    "co.jp": ("JPY", False), "com.mx": ("MXN", False), "sg": ("SGD", False), "ae": ("AED", False), "sa": ("SAR", False),
    "eg": ("EGP", False), "cn": ("CNY", False), "ie": ("EUR", False), "co.za": ("ZAR", False),
    "de": ("EUR", True), "fr": ("EUR", True), "it": ("EUR", True), "es": ("EUR", True), "nl": ("EUR", True), "com.be": ("EUR", True),
    "se": ("SEK", True), "pl": ("PLN", True), "com.br": ("BRL", True), "com.tr": ("TRY", True),
}
HOST = re.compile(r"^(?:www\.)?amazon\.([a-z.]+)$")
ASIN = re.compile(r"/(?:dp|gp/product|gp/aw/d)/([A-Za-z0-9]{10})(?:[/?]|$)")
# A symbol that names one currency. "$" is not here, because many currencies use it.
SYMBOLS = {"£": "GBP", "€": "EUR", "₹": "INR", "¥": "JPY", "￥": "JPY", "R$": "BRL", "zł": "PLN", "kr": "SEK", "₺": "TRY", "TL": "TRY"}
# The image list is JSON, or JSON in a JavaScript string: 'colorImages': { 'initial': A.$.parseJSON('[...]') }.
IMAGES = re.compile(r"""['"]colorImages['"]\s*:\s*\{\s*['"]initial['"]\s*:\s*(?:[\w.$]+\(\s*')?(?=\[)""")


def market(url):
    """The domain ending of an Amazon URL, or None."""
    found = HOST.match((urlsplit(url).hostname or "").lower())
    return found.group(1) if found and found.group(1) in MARKETS else None


def asin_of(url):
    found = ASIN.search(urlsplit(url).path + "/")
    return found.group(1).upper() if found else None


def match(url):
    return market(url) is not None and asin_of(url) is not None


def plan(url):
    # This address drops tracking parameters and gives the same page.
    return [f"https://{urlsplit(url).hostname.lower()}/dp/{asin_of(url)}"]


def price(display, ending):
    """{"amount", "currency", "display"} from a price as the page shows it. None if there is no number."""
    display = clean(display)
    digits = re.search(r"\d[\d.,\s  ']*", display or "")
    if not digits:
        return None
    currency, comma = MARKETS.get(ending, ("USD", False))
    currency = next((code for symbol, code in SYMBOLS.items() if symbol in display), currency)
    number_text = re.sub(r"[\s  ']", "", digits.group()).rstrip(".,")
    # 1.234,56 on .de and similar domains. 1,234.56 on .com and similar domains.
    number_text = number_text.replace(".", "").replace(",", ".") if comma else number_text.replace(",", "")
    try:
        amount = float(number_text)
    except ValueError:
        amount = None
    return {"amount": amount, "currency": currency, "display": display}


def decimal(value, comma):
    """The first number of a text such as "4.6 out of 5 stars", with the domain's decimal mark."""
    found = re.search(r"\d+(?:[.,]\d+)?", value or "")
    if not found:
        return None
    return float(found.group().replace(",", ".") if comma else found.group().replace(",", ""))


def images(root):
    """The product images, largest version of each."""
    for script in root.iter("script"):
        # In a JavaScript string, an apostrophe has a backslash, which JSON does not allow.
        text = (script.text or "").replace("\\'", "'")
        found = IMAGES.search(text)
        if not found:
            continue
        try:
            entries = json.JSONDecoder(strict=False).raw_decode(text, found.end())[0]
        except ValueError:
            continue
        addresses = [entry.get("hiRes") or entry.get("large") for entry in entries if isinstance(entry, dict)]
        if any(addresses):
            return [address for address in addresses if address]
    landing = first(root, '//*[@id="landingImage"]', '//*[@id="imgBlkFront"]')
    if landing is None:
        return []
    if landing.get("data-old-hires"):
        return [landing.get("data-old-hires")]
    try:
        # The keys of this map are image addresses. The values are their sizes.
        sizes = json.loads(landing.get("data-a-dynamic-image") or "{}")
    except ValueError:
        sizes = {}
    return sorted(sizes, key=lambda address: -(sizes[address][0] if isinstance(sizes[address], list) and sizes[address] else 0))


def details(root):
    """Label and value of each row in the detail tables."""
    found = {}
    for table in ("productDetails_techSpec_section_1", "productDetails_detailBullets_sections1", "productDetails_techSpec_section_2",
                  "productDetails_db_sections"):
        for row in root.xpath(f'//*[@id="{table}"]//tr'):
            label, value = find_text(row, "./th"), find_text(row, "./td")
            if label and value:
                found.setdefault(label.rstrip(":").strip(), value)
    # The overview table near the title. A long value is in the page two times: in full, and cut for the screen.
    for row in root.xpath('//*[@id="productOverview_feature_div"]//tr'):
        cells = row.xpath("./td")
        if len(cells) == 2:
            label = clean(cells[0].text_content())
            value = find_text(cells[1], f'.//span[{has("a-truncate-full")}]') or clean(cells[1].text_content())
            if label and value:
                found.setdefault(label, value)
    for item in root.xpath('//*[@id="detailBullets_feature_div"]//li'):
        label = find_text(item, f'.//span[{has("a-text-bold")}]')
        if not label:
            continue
        whole = clean(item.text_content())
        value = whole[len(label):].strip() if whole.startswith(label) else whole
        label = label.rstrip(": ‏‎").strip()
        if label and value and "Customer Reviews" not in label and "Best Sellers Rank" not in label:
            found.setdefault(label, value)
    return found


def brand(root):
    byline = find_text(root, '//*[@id="bylineInfo"]')
    if byline:
        for pattern in (r"^Visit the (.+?) Store$", r"^Brand:\s*(.+)$", r"^Besuche den (.+?)-Store$", r"^Marke:\s*(.+)$",
                        r"^Visiter la boutique (.+)$", r"^Marque\s*:\s*(.+)$", r"^Visita lo Store di (.+)$", r"^Visita la tienda de (.+)$",
                        r"^Marca:\s*(.+)$"):
            found = re.match(pattern, byline)
            if found:
                return found.group(1).strip()
    return find_text(root, f'//tr[{has("po-brand")}]/td[2]') or byline


def hidden_price(root):
    """The price from the form fields of the buy box, or from the data for the page's scripts. None if there is none."""
    for field in ("items[0.base][customerVisiblePrice][displayString]", "displayString"):
        for node in root.xpath("//input[@type='hidden'][@name=$name]", name=field):
            if clean(node.get("value")):
                return clean(node.get("value"))
    for amount, unit in (("twister-plus-price-data-price", "twister-plus-price-data-price-unit"), ("attach-base-product-price", "attach-base-product-currency-symbol"),
                         ("priceValue", "priceSymbol")):
        node, symbol = first(root, f'//input[@id="{amount}"]'), first(root, f'//input[@id="{unit}"]')
        if node is not None and clean(node.get("value")):
            return (clean(symbol.get("value")) if symbol is not None else "") + clean(node.get("value"))
    total = find_text(root, f'//*[@id="tp_price_block_total_price_ww"]//span[{has("a-offscreen")}]')
    if total:
        return total
    for node in root.xpath(f'//div[{has("twister-plus-buying-options-price-data")}]|//script[@type="a-state"]'):
        found = re.search(r'"displayPrice"\s*:\s*"([^"]+)"', node.text_content())
        if found:
            return clean(found.group(1))
    return None


def availability(root):
    return find_text(root, '//*[@id="availability"]//span', '//*[@id="availability"]', '//*[@id="outOfStock"]//span',
                     '//*[@id="availabilityInsideBuyBox_feature_div"]//span', '//*[@id="exports_desktop_outOfStock_buybox_message_feature_div"]//span')


def bundle_card(root, asin):
    """The card of this product in "Frequently bought together" ("This item: ..."), or None.

    The card is for the same ASIN, so its price and its stock text are those of this product. The
    cards of the other products in the widget have other ASINs.
    """
    if not asin:
        return None
    cards = root.xpath('//*[@data-price-totals or starts-with(@id, "sims-productBundle")]//*[@data-csa-c-item-id=$item]', item=f"amzn1.asin.{asin}")
    return cards[0] if cards else None


def extract(page):
    if page.document is None:
        return None
    root = page.document.root
    title = find_text(root, '//*[@id="productTitle"]')
    if not title:
        return None
    ending = market(page.url) or "com"
    comma = MARKETS[ending][1]
    asin = asin_of(page.url) or (first(root, '//input[@id="ASIN"]').get("value") if first(root, '//input[@id="ASIN"]') is not None else None)
    offscreen = f'//span[{has("a-offscreen")}]'
    shown = find_text(
        root,
        f'//*[@id="corePrice_feature_div"]//span[{has("a-price")}]{offscreen}',
        f'//*[@id="corePriceDisplay_desktop_feature_div"]//span[{has("priceToPay")}]{offscreen}',
        f'//span[{has("priceToPay")}]{offscreen}',
        '//*[@id="price_inside_buybox"]',
        f'//*[@id="corePrice_desktop"]//span[{has("a-price")}]{offscreen}',
        f'//*[@id="apex_desktop"]//span[{has("a-price")}]{offscreen}',
        '//*[@id="priceblock_ourprice"]',
        '//*[@id="priceblock_dealprice"]',
    )
    if not shown:
        # Some layouts leave the hidden price text empty, and show the price in parts.
        part = first(root, f'//span[{has("priceToPay")}]', f'//*[@id="corePriceDisplay_desktop_feature_div"]//span[{has("a-price")}]')
        if part is not None:
            whole = find_text(part, f'.//span[{has("a-price-whole")}]')
            if whole:
                shown = (find_text(part, f'.//span[{has("a-price-symbol")}]') or "") + whole + (find_text(part, f'.//span[{has("a-price-fraction")}]') or "")
    # The buy box also has the price in form fields and in data for the page's scripts.
    shown = shown or hidden_price(root)
    if not shown:
        # The last candidate: the first price in the buy box, then in the product column.
        shown = find_text(root, *(f'//*[@id="{box}"]//span[{has("a-price")} and not({has("a-text-price")})]{offscreen}'
                                  for box in ("buybox", "desktop_buybox", "apex_desktop", "apex_mobile", "centerCol")))
    stock = availability(root)
    if not shown or not stock:
        # A page without the price block: "Frequently bought together" can have the price and the stock text.
        card = bundle_card(root, asin)
        if card is not None:
            shown = shown or find_text(card, f'.//span[{has("a-price")} and not({has("a-text-price")})]{offscreen}')
            stock = stock or find_text(card, f'.//span[{has("a-color-attainable")}]', f'.//span[{has("a-color-success")}]')
    rating = first(root, '//*[@id="acrPopover"]')
    reviews = re.sub(r"\D", "", find_text(root, '//*[@id="acrCustomerReviewText"]') or "")
    bullets = [clean(item.text_content()) for item in root.xpath(f'//*[@id="feature-bullets"]//li[not({has("aok-hidden")})]//span[{has("a-list-item")}]')]
    return {
        "asin": asin,
        "url": f"https://{urlsplit(page.url).hostname}/dp/{asin}" if asin else page.url,
        "title": title,
        "brand": brand(root),
        "price": price(shown, ending) if shown else None,
        "list_price": price(find_text(root, f'//span[{has("basisPrice")}]{offscreen}'), ending),
        "availability": stock,
        "rating": decimal(rating.get("title"), comma) if rating is not None else None,
        "review_count": int(reviews) if reviews else None,
        "bullets": [bullet for bullet in bullets if bullet],
        "description": find_text(root, '//*[@id="productDescription"]'),
        "images": images(root),
        "categories": [clean(link.text_content()) for link in root.xpath('//*[@id="wayfinding-breadcrumbs_feature_div"]//a') if clean(link.text_content())],
        "details": details(root),
        "seller": find_text(root, '//*[@id="sellerProfileTriggerId"]', '//*[@id="merchantInfo"]',
                            f'//*[@id="merchantInfoFeature_feature_div"]//span[{has("offer-display-feature-text-message")}]'),
    }


def canonical(data):
    return data.get("url")


def incomplete(data):
    """The warning for a product page without a price and without an availability, else None."""
    if data.get("price") or data.get("availability"):
        return None
    return "the page has no price and no availability: Amazon does not send them to each route"


def write(data, bare):
    def fact(label, value):
        return None if value in (None, "", []) else (f"{label}: {value}" if bare else f"- {label}: {value}")

    cost, was = data.get("price") or {}, data.get("list_price") or {}
    rating = data.get("rating")
    if rating is not None and data.get("review_count") is not None:
        rating = f"{rating} out of 5 ({data['review_count']:,} reviews)"
    elif rating is not None:
        rating = f"{rating} out of 5"
    lines = [("" if bare else "# ") + (data.get("title") or ""), ""]
    lines += [fact("Price", cost.get("display")), fact("List price", was.get("display")), fact("Brand", data.get("brand")),
              fact("Rating", rating), fact("Availability", data.get("availability")), fact("Seller", data.get("seller")),
              fact("ASIN", data.get("asin")), fact("Categories", " > ".join(data.get("categories") or []))]
    if data.get("bullets"):
        lines += ["", "About this item" if bare else "## About this item", ""]
        lines += [bullet if bare else f"- {bullet}" for bullet in data["bullets"]]
    if data.get("description"):
        lines += ["", "Description" if bare else "## Description", "", data["description"]]
    if data.get("details"):
        lines += ["", "Details" if bare else "## Details", ""]
        lines += [f"{label}: {value}" if bare else f"- {label}: {value}" for label, value in data["details"].items()]
    return plain(lines)


def markdown(data):
    return write(data, False)


def text(data):
    return write(data, True)
