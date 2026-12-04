"""Place details from the address row that Maps displays to the reader."""

import re
from urllib.parse import urlsplit

from . import dom, realty

NAME = "google_maps_place"
SITE = "google_maps"

# Google's published country domains: https://www.google.com/supported_domains
GOOGLE_SUFFIXES = frozenset("""
com ad ae com.af com.ag al am co.ao com.ar as at com.au az ba com.bd be bf bg com.bh bi bj com.bn com.bo com.br bs bt
co.bw by com.bz ca cd cf cg ch ci co.ck cl cm cn com.co co.cr com.cu cv com.cy cz de dj dk dm com.do dz com.ec ee
com.eg es com.et fi com.fj fm fr ga ge gg com.gh com.gi gl gm gr com.gt gy com.hk hn hr ht hu co.id ie co.il im
co.in iq is it je com.jm jo co.jp co.ke com.kh ki kg co.kr com.kw kz la com.lb li lk co.ls lt lu lv com.ly co.ma
md me mg mk ml com.mm mn com.mt mu mv mw com.mx com.my co.mz com.na com.ng com.ni ne nl no com.np nr nu co.nz
com.om com.pa com.pe com.pg com.ph com.pk pl pn com.pr ps pt com.py com.qa ro ru rw com.sa com.sb sc se com.sg sh
si sk com.sl sn so sm sr st com.sv td tg co.th com.tj tl tm tn to com.tr tt com.tw co.tz com.ua co.ug co.uk com.uy
co.uz com.vc co.ve co.vi com.vn vu ws rs co.za co.zm co.zw cat
""".split())


def google_host(host):
    """The prefix of a Google-owned country domain, or None. The bare domain has the empty prefix."""
    before, label, suffix = ("." + host.rstrip(".")).rpartition(".google.")
    return before.lstrip(".") if label and suffix in GOOGLE_SUFFIXES else None


def match(url):
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    host = (parts.hostname or "").rstrip(".")
    if parts.scheme not in ("http", "https") or parts.username is not None or port not in (None, 80, 443):
        return False
    maps_path = parts.path == "/maps" or parts.path.startswith("/maps/")
    prefix = google_host(host)
    return (prefix == "maps" or host == "maps.app.goo.gl"
            or (maps_path and (prefix in ("", "www") or host == "goo.gl")))


def plan(url):
    return [url]


def displayed_address(panel):
    # Maps uses either an address button or an icon labelled "Address" next to the value.
    label = dom.text(panel, './/*[@aria-label and (self::button or @role="button")]/@aria-label[starts-with(., "Address:")]')
    if label:
        return dom.clean(label.partition(":")[2])
    row = dom.text(panel, './/*[@aria-label="Address"]/following-sibling::*[1]',
                   './/*[@data-item-id="address"]', './/*[@data-tooltip="Copy address"]', './/address')
    # Map-pin and copy icons are private-use font glyphs, including in the text of some buttons.
    return dom.clean(re.sub(r"[\ue000-\uf8ff]", "", row or "")) or None


def place_details(page):
    if page.document is None:
        return None
    root = page.document.root
    visible = 'not(ancestor-or-self::*[@hidden or @aria-hidden="true"])'
    if root.xpath(f'//*[@role="feed"][{visible}]'):
        return None
    for panel in root.xpath(f'//*[self::main or @role="main"][.//h1][{visible}]'):
        name = dom.text(panel, ".//h1")
        address = displayed_address(panel)
        if name and address:
            return name, address
    return None


US_COUNTRIES = {"us", "usa", "united states", "united states of america"}
US_STATES = set(realty.STATES.values()) | {"AS", "GU", "MP", "VI", "AA", "AE", "AP"}
ZIP = r"[0-9]{5}(?:-[0-9]{4})?"
REGION = re.compile(rf"(?P<state>[a-zA-Z ]+?)(?:\s+(?P<zip>{ZIP}))?$")


def address_facts(display):
    """Split the labelled US address from the right. Realty handles street suffixes, units, states and ZIP+4."""
    parts = [part.strip() for part in display.split(",") if part.strip()]
    if parts and parts[-1].lower().replace(".", "") in US_COUNTRIES:
        parts.pop()
    if len(parts) >= 2 and re.fullmatch(ZIP, parts[-1]):
        parts[-2:] = [" ".join(parts[-2:])]
    region = REGION.fullmatch(parts[-1]) if parts else None
    if region and realty.state_code(region["state"]) in US_STATES and len(parts) >= 2:
        facts = {"state": region["state"], "zip": region["zip"]}
        if len(parts) == 2 and re.match(r"^\d+\w*\s+", parts[0]):
            facts["street"] = parts[0]
        else:
            facts.update(street=", ".join(parts[:-2]), city=parts[-2])
        return facts
    if len(parts) == 1 and re.match(r"^\d+\w*\s+", parts[0]):
        return {"street": parts[0]}
    # Keep the displayed wording when it cannot be split into the US property fields.
    return {"shown": display}


def record(url, display):
    return realty.record(SITE, {"url": url, **address_facts(display)})


def extract(page):
    details = place_details(page)
    return record(page.url, details[1]) if details else None


canonical = realty.canonical
incomplete = realty.incomplete
markdown = realty.markdown
text = realty.text
