"""HTML to Markdown, text, and clean HTML; links, images, and metadata.

The Markdown renderer is ported from sharp-search src/fetch.py (MIT). tests/test_render.py is its
specification.
"""

import copy
import re
from urllib.parse import urldefrag, urljoin

import lxml.etree
import lxml.html

MAX_ADDRESS = 500  # longest link target written to Markdown

DROPPED = {
    "script", "style", "noscript", "svg", "canvas", "iframe", "object", "head", "nav", "footer", "aside", "button", "select", "textarea",
}
DROPPED_ROLES = {"navigation", "banner", "contentinfo", "complementary", "search", "dialog"}
HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
BLOCKS = {
    "address", "article", "blockquote", "details", "div", "dl", "dd", "dt", "fieldset", "figcaption", "figure", "form", "header", "hr",
    "main", "ol", "p", "section", "summary", "table", "td", "th", "ul",
}
# The most text in a table cell for its row to be one line. A table that lays out a page has cells with more.
CELL = 1000

# React's streaming SSR moves late content into place with $RC(boundary, content) and
# $RS(segment, placeholder).
STREAMED = re.compile(r'\$(RC|RS)\("([^"]+)","([^"]+)"\)')

FENCE = "```"
# Marks a <pre> in the text output, which has no code fences. It is a Unicode noncharacter, so no page has it.
PRE = "﷐"
KEPT_ATTRIBUTES = {"href", "src", "alt", "title", "colspan", "rowspan"}
WEB = ("http://", "https://")


def inline(text):
    return re.sub(r"\s+", " ", text or "")


def dropped(node):
    return node.tag in DROPPED or node.get("role") in DROPPED_ROLES or node.get("hidden") is not None or node.get("aria-hidden") == "true"


def render(node, base, out, plain=False):
    """Write a node as Markdown. With `plain`, write the same walk without Markdown syntax and link targets."""
    tag = node.tag if isinstance(node.tag, str) else None
    if tag is None or dropped(node):
        return
    # Streamed pages put content in <template>, but one with only text holds data, like a site's settings as JSON.
    if tag == "template" and not len(node):
        return
    if tag == "pre":
        fence = PRE if plain else FENCE
        out.append(f"\n\n{fence}\n" + node.text_content().strip("\n") + f"\n{fence}\n\n")
        return
    if tag == "tr" and (row := cells(node, base, plain)) is not None:
        if any(row):
            out.append("\n" + "\t".join(row) if plain else "\n| " + " | ".join(row))
        return
    if tag == "br":
        out.append("\n")
    elif tag in BLOCKS:
        out.append("\n\n")
    elif tag in HEADINGS:
        out.append("\n\n" if plain else "\n\n" + "#" * int(tag[1]) + " ")
    elif tag == "li":
        out.append("\n" if plain else "\n- ")

    start = len(out)
    out.append(inline(node.text))
    for child in node:
        render(child, base, out, plain)
        out.append(inline(child.tail))
    if tag == "a" and not plain:
        href = join(base, node.get("href") or "")
        label = "".join(out[start:]).strip()
        if label and href.startswith(WEB) and urldefrag(href)[0] != urldefrag(base)[0] and len(href) <= MAX_ADDRESS:
            # A link within the site is written from the site's root, when that leads back to the same address.
            path = href.removeprefix(urljoin(base, "/")[:-1])
            out[start:] = [f"[{label}]({path if join(base, path) == href else href})"]

    if tag in BLOCKS or tag in HEADINGS:
        out.append("\n\n")


def cells(row, base, plain=False):
    """The cells of a table row, when the row is one line. None for a row that lays out a page, with a long text, code or another table: its cells are blocks."""
    found = list(row.iter("td", "th"))
    if not found or list(row.iter("pre", "table")) or any(len(inline(cell.text_content())) > CELL for cell in found):
        return None
    return [inline(text_of([cell], base, plain)) for cell in found]


def move_into_place(source, anchor):
    if source.text:
        previous = anchor.getprevious()
        if previous is not None:
            previous.tail = (previous.tail or "") + source.text
        else:
            anchor.getparent().text = (anchor.getparent().text or "") + source.text
    for child in list(source):
        anchor.addprevious(child)
    source.drop_tree()


def place_streamed(roots):
    nodes = [node for root in roots for node in root.iter()]
    found = {node.get("id"): node for node in nodes if isinstance(node.tag, str) and node.get("id")}
    for script in [node for node in nodes if node.tag == "script"]:
        for call, first, second in STREAMED.findall(script.text or ""):
            moved, there = (found.get(first), found.get(second)) if call == "RS" else (found.get(second), found.get(first))
            if moved is None or there is None or moved.getparent() is None or there.getparent() is None:
                continue
            if call == "RS":
                move_into_place(moved, there)
                there.drop_tree()
                continue
            # The loading fallback runs up to the matching <!--/$--> comment.
            loading, depth, end = [there], 0, None
            for node in there.itersiblings():
                if node.tag is lxml.etree.Comment:
                    if node.text == "/$" and depth == 0:
                        end = node
                        break
                    depth += {"$": 1, "$?": 1, "$!": 1, "/$": -1}.get(node.text, 0)
                loading.append(node)
            if end is not None:
                for node in loading:
                    node.getparent().remove(node)
                move_into_place(moved, end)


def text_of(nodes, base, plain=False):
    out = []
    for node in nodes:
        render(node, base, out, plain)
    fence = PRE if plain else FENCE
    lines, code = [], False
    for line in "".join(out).split("\n"):
        if line.strip() == fence:
            code = not code
            if plain:
                continue
            line = fence
        lines.append(line.rstrip() if code else line.strip())
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def join(base, address):
    """urljoin, but an address that is not a valid URL gives an empty string."""
    try:
        return urljoin(base, address)
    except ValueError:
        return ""


def remove(node):
    """Remove a node, and keep the text that follows it."""
    parent = node.getparent()
    if node.tail:
        previous = node.getprevious()
        if previous is not None:
            previous.tail = (previous.tail or "") + node.tail
        else:
            parent.text = (parent.text or "") + node.tail
    parent.remove(node)


def image_address(node, base):
    """The address of an <img>: `src`, else the first `srcset` entry, else the `data-src` of a lazy image."""
    first = ((node.get("srcset") or "").strip().split(",")[0].split() or [""])[0]
    for value in (node.get("src"), first, node.get("data-src")):
        address = join(base, (value or "").strip()) if (value or "").strip() else ""
        if address.startswith(WEB):
            return address
    return None


def clean(node, base):
    """Drop what the renderer drops, drop comments, keep a small set of attributes, and make URLs absolute."""
    for child in list(node):
        if not isinstance(child.tag, str) or dropped(child) or (child.tag == "template" and not len(child)):
            remove(child)
        else:
            clean(child, base)
    source = image_address(node, base) if node.tag == "img" else None
    for name in list(node.attrib):
        if name not in KEPT_ATTRIBUTES:
            del node.attrib[name]
    if source:
        node.set("src", source)
    for name in ("href", "src"):
        value = node.get(name)
        if value is None:
            continue
        address = join(base, value.strip())
        # A script or a data address has no use in clean HTML.
        if address.startswith(WEB + ("mailto:", "tel:")):
            node.set(name, address)
        else:
            del node.attrib[name]


class Document:
    """A parsed HTML page."""

    def __init__(self, body, base, charset=None):
        self.base = base
        # lxml doesn't know every charset name that Python does.
        if charset:
            body = body.decode(charset, errors="replace").encode()
        try:
            self.root = lxml.html.fromstring(body, parser=lxml.html.HTMLParser(encoding="utf-8") if charset else None)
        except (lxml.etree.LxmlError, ValueError):
            self.root = lxml.html.fromstring(b"<html><body></body></html>")
        # lxml parses content after </html> as extra root elements.
        self.roots = [self.root, *self.root.itersiblings()]
        place_streamed(self.roots)
        self._texts = {}
        self._main = False

    @property
    def title(self):
        return inline(self.root.findtext(".//title") or "").strip()

    def main(self):
        """The one <main> (else the one <article>), when its text is more than half of the page text. Else None."""
        if self._main is False:
            self._main = None
            found = self.root.xpath("//main") or self.root.xpath("//article")
            if len(found) == 1 and len(text_of(found, self.base)) * 2 > len(self.markdown(False)):
                self._main = found[0]
        return self._main

    def _text(self, main, plain):
        if (main, plain) not in self._texts:
            chosen = self.main() if main else None
            self._texts[main, plain] = text_of(self.roots if chosen is None else [chosen], self.base, plain)
        return self._texts[main, plain]

    def markdown(self, main=True):
        return self._text(main, False)

    def text(self, main=True):
        return self._text(main, True)

    def clean_html(self, main=True):
        chosen = self.main() if main else None
        if chosen is not None:
            nodes = [chosen]
        else:
            body = self.root if self.root.tag == "body" else self.root.find(".//body")
            nodes = [self.root if body is None else body]
            # lxml puts content after </html> in more <html> elements. Only their content is page content.
            for root in self.roots[1:]:
                for node in root if root.tag == "html" else [root]:
                    nodes.extend(node if node.tag == "body" else [node])
        parts = []
        for node in nodes:
            if not isinstance(node.tag, str) or dropped(node) or (node.tag == "template" and not len(node)):
                continue
            node = copy.deepcopy(node)
            clean(node, self.base)
            parts.append(lxml.html.tostring(node, encoding="unicode", with_tail=False))
        return "\n".join(parts)

    def elements(self, *tags):
        """Every element with one of these tags, in page order, also in content after </html>."""
        return [node for root in self.roots if isinstance(root.tag, str) for node in root.iter(*tags)]

    def link_count(self):
        """How many links lead to other pages, menus included. A bot check has next to none."""
        addresses = [(a.get("href") or "").strip().lower() for a in self.elements("a")]
        return sum(bool(address) and not address.startswith(("#", "javascript:", "mailto:", "tel:")) for address in addresses)

    def links(self):
        """Every <a href> with an http(s) target: absolute, no duplicates, with its text."""
        found = {}
        for a in self.elements("a"):
            address = join(self.base, (a.get("href") or "").strip()) if (a.get("href") or "").strip() else ""
            if not address.startswith(WEB):
                continue
            text = inline(a.text_content()).strip()
            if address not in found or (text and not found[address]):
                found[address] = text
        return [{"url": address, "text": text} for address, text in found.items()]

    def images(self):
        """Every <img> with an http(s) source: absolute, no duplicates, with its alt text."""
        found = {}
        for image in self.elements("img"):
            address = image_address(image, self.base)
            if not address:
                continue
            alt = inline(image.get("alt")).strip()
            if address not in found or (alt and not found[address]):
                found[address] = alt
        return [{"url": address, "alt": alt} for address, alt in found.items()]

    def metadata(self):
        named, open_graph, twitter = {}, {}, {}
        for meta in self.root.iter("meta"):
            content = meta.get("content")
            if content is None:
                continue
            for key in {(meta.get("property") or "").strip().lower(), (meta.get("name") or "").strip().lower()} - {""}:
                named.setdefault(key, content.strip())
                if key.startswith("og:"):
                    open_graph.setdefault(key, content.strip())
                elif key.startswith("twitter:"):
                    twitter.setdefault(key, content.strip())
        canonical = None
        for link in self.root.iter("link"):
            if "canonical" in (link.get("rel") or "").lower().split() and (link.get("href") or "").strip():
                canonical = join(self.base, link.get("href").strip()) or None
                break
        language = self.root.get("lang") if self.root.tag == "html" else None
        return {
            "title": self.title or open_graph.get("og:title") or None,
            "description": named.get("description") or open_graph.get("og:description") or None,
            "canonical": canonical,
            "lang": (language or "").strip() or None,
            "site_name": open_graph.get("og:site_name") or None,
            "published_time": named.get("article:published_time") or None,
            "modified_time": named.get("article:modified_time") or None,
            "open_graph": open_graph,
            "twitter": twitter,
        }


def empty_metadata():
    """The metadata of a page that is not HTML."""
    return {"title": None, "description": None, "canonical": None, "lang": None, "site_name": None, "published_time": None,
            "modified_time": None, "open_graph": {}, "twitter": {}}
