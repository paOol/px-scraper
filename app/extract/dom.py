"""Small helpers for the site extractors: element lookups without a CSS library, and Markdown output."""

import re

from .. import render


def has(name):
    """An XPath test for one CSS class."""
    return f'contains(concat(" ", normalize-space(@class), " "), " {name} ")'


def clean(text):
    """One line of text, without the direction marks that some pages put around labels."""
    return re.sub(r"\s+", " ", re.sub(r"[‎‏‪-‮]", "", text or "")).strip()


def first(node, *paths):
    """The first element that one of the XPath expressions finds, in the order of the expressions."""
    for path in paths:
        found = node.xpath(path)
        if found:
            return found[0]
    return None


def text(node, *paths):
    """The first text that is not empty, from the elements that the XPath expressions find."""
    for path in paths:
        for found in node.xpath(path):
            value = clean(found if isinstance(found, str) else found.text_content())
            if value:
                return value
    return None


def number(value, kind=float):
    """A number from JSON or from text such as "1,234". None if there is none."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return kind(value)
    found = re.search(r"-?\d[\d,]*(?:\.\d+)?", str(value))
    try:
        return kind(float(found.group().replace(",", ""))) if found else None
    except (ValueError, OverflowError):
        return None


def markdown_of(node, base):
    """An element's content as Markdown."""
    return render.text_of([node], base)


def plain(lines):
    """Join lines to one text, with at most one empty line between two blocks."""
    return re.sub(r"\n{3,}", "\n\n", "\n".join(line for line in lines if line is not None)).strip()
