"""The generic extractor: JSON-LD, OpenGraph, meta tags, and embedded data. It works on any HTML page."""

import json
import re

NAME = "generic"

# Data that a page framework assigns to a global name, such as window.__NUXT__ = {...}.
ASSIGNED = re.compile(r"(?:window\.|self\.|globalThis\.)?(__[A-Z][A-Z0-9_]*__)\s*=\s*(?=[\[{(\"'])")


def parse(text):
    """JSON from a script, or None. Many pages put raw line breaks in JSON strings, which strict JSON does not allow."""
    try:
        return json.loads(text, strict=False)
    except ValueError:
        return None


def json_ld(document):
    """Every JSON-LD block, parsed, with each @graph flattened. A block that does not parse is skipped."""
    found = []
    for script in document.elements("script"):
        if (script.get("type") or "").split(";")[0].strip().lower() != "application/ld+json":
            continue
        block = parse(script.text or "")
        for item in block if isinstance(block, list) else [block]:
            if isinstance(item, dict) and isinstance(item.get("@graph"), list):
                found.extend(item["@graph"])
            elif item is not None:
                found.append(item)
    return found


def embedded(document, full):
    """Large data that the page embeds for its own scripts. Without `full`, only the names, with null values."""
    found = {}
    for script in document.elements("script"):
        kind = (script.get("type") or "").split(";")[0].strip().lower()
        name = (script.get("id") or "").strip()
        text = script.text or ""
        if kind == "application/json" and name:
            found.setdefault(name, parse(text) if full else None)
        elif kind in ("", "text/javascript", "application/javascript", "module"):
            for match in ASSIGNED.finditer(text):
                if match.group(1) in found:
                    continue
                value = None
                if full:
                    try:
                        value = json.JSONDecoder(strict=False).raw_decode(text, match.end())[0]
                    except ValueError:
                        # The data is JavaScript, not JSON. Give the script as it is.
                        value = text[match.end():]
                found[match.group(1)] = value
    return found


def extract(page, embedded_data=False):
    data = {"json_ld": [], "open_graph": {}, "twitter": {}, "meta": {}, "embedded": {}}
    document = page.document
    if document is None:
        # A JSON page has no tags. Its content is the data.
        if page.kind.endswith("json"):
            data["document"] = parse(page.decoded())
        return data
    metadata = document.metadata()
    data["json_ld"] = json_ld(document)
    data["open_graph"] = metadata["open_graph"]
    data["twitter"] = metadata["twitter"]
    for meta in document.elements("meta"):
        name = (meta.get("name") or meta.get("property") or "").strip().lower()
        content = meta.get("content")
        if name and content is not None and not name.startswith(("og:", "twitter:")):
            data["meta"].setdefault(name, content.strip())
    data["embedded"] = embedded(document, embedded_data)
    return data
