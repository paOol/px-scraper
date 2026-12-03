"""The renderer. Class Markdown is ported from sharp-search tests/test.py (MIT): it is the specification of the Markdown output."""

import unittest

from app import fetch, render


def page_text(body, base, charset):
    document = render.Document(body, base, charset)
    return document.title, document.markdown()


class Markdown(unittest.TestCase):
    def test_content_after_html_and_in_templates_with_undeclared_utf8(self):
        body = "<html><body><main><p>Post</p></main></body></html><template><p>A reply, sent after the page ✓</p></template>".encode()
        response = type("Response", (), {"charset_encoding": None})
        self.assertIn("A reply, sent after the page ✓", page_text(body, "https://site.test/", fetch.charset_of(response, body))[1])

    def test_templates_with_only_text_are_dropped(self):
        body = b'<html><body><p>Docs</p><template id="config">{"theme": "dark", "name": "Docs"}</template></body></html>'
        self.assertEqual(page_text(body, "https://site.test/", "utf-8")[1], "Docs")

    def test_react_streamed_content(self):
        body = b'<html><body><main><h1>Post</h1><!--$?--><template id="B:0"></template><p>Loading</p><!--/$--></main><div hidden id="S:0"><p>A reply</p></div><script>$RC("B:0","S:0")</script></body></html>'
        self.assertEqual(page_text(body, "https://site.test/", "utf-8")[1].replace("\n\n", " / "), "# Post / A reply")

    def test_links(self):
        body = b'<html><body><p><a href="#details">Details</a> of this page, <a href="/other#top">another page</a>, <a href="//site.test//cdn.test/x">an odd one</a>, <a href="https://else.test/">another site</a> and <a href="/ad?t=' + b"x" * 600 + b'">an ad</a></p></body></html>'
        self.assertEqual(page_text(body, "https://site.test/page", "utf-8")[1], "Details of this page, [another page](/other#top), [an odd one](https://site.test//cdn.test/x), [another site](https://else.test/) and an ad")

    def test_elements(self):
        body = b"<html><title>T</title><nav>Menu</nav><h2>Steps</h2><ul><li>One</li><li>Two</li></ul><table><tr><td>a</td><td>b</td></tr></table><pre>x  = 1\n  y</pre><footer>Legal</footer></html>"
        self.assertEqual(page_text(body, "https://site.test/", "utf-8"), ("T", "## Steps\n\n- One\n- Two\n\n| a | b\n\n```\nx  = 1\n  y\n```"))

    def test_table_row_is_one_line(self):
        body = b'<html><body><table><tr><th><p>Name</p></th><th>Size<br>(MB)</th></tr><tr><td></td><td> </td></tr><tr><td><ul><li>a</li><li>b</li></ul></td><td><a href="/x">1</a></td></tr></table></body></html>'
        self.assertEqual(page_text(body, "https://site.test/", "utf-8")[1], "| Name | Size (MB)\n| - a - b | [1](/x)")

    def test_table_that_lays_out_a_page_is_blocks(self):
        text = b"word " * 300
        body = b"<html><body><table><tr><td>Menu</td><td><table><tr><td>a</td><td>b</td></tr></table></td></tr><tr><td>1<br>2</td><td><pre>x  = 1\n  y</pre></td></tr><tr><td><p>" + text + b"</p><p>End</p></td></tr></table></body></html>"
        self.assertEqual(page_text(body, "https://site.test/", "utf-8")[1], "Menu\n\n| a | b\n\n1\n2\n\n```\nx  = 1\n  y\n```\n\n" + text.decode().strip() + "\n\nEnd")

    def test_form_content_is_kept(self):
        # Some sites wrap the whole page in a form.
        body = b'<html><body>Shop<form><h1>Board</h1><label>Price <b>10</b></label><input value="1"><select><option>IT</option></select><textarea>Note</textarea><button>Buy</button></form></body></html>'
        self.assertEqual(page_text(body, "https://site.test/", "utf-8")[1], "Shop\n\n# Board\n\nPrice 10")


PAGE = b"""<html lang="en-GB"><head>
<title> The  title </title>
<meta name="Description" content="A short description">
<link rel="canonical" href="/canonical">
<meta property="og:title" content="OG title"><meta property="og:site_name" content="The Site">
<meta name="twitter:card" content="summary"><meta property="article:published_time" content="2026-01-02T03:04:05Z">
<meta property="article:modified_time" content="2026-02-03T04:05:06Z">
</head><body>
<nav><a href="/menu">Menu</a></nav>
<main>
<h1>Heading</h1>
<p class="lead" onclick="x()">Read <a href="/next?a=1#part" title="Next" target="_blank">the next page</a> or <a href="https://else.test/">another site</a>.</p>
<!-- a comment -->
<ul><li>One</li><li>Two</li></ul>
<table><tr><td colspan="2">a</td><td rowspan="1" style="color: red">b</td></tr></table>
<pre>x  = 1
  y</pre>
<img src="/a.png" alt="First"><img srcset="/b-1x.png 1x, /b-2x.png 2x" alt="Second"><img src="data:image/gif;base64,AAAA" data-src="/lazy.png">
<img src="/a.png" alt="Again"><a href="javascript:void(0)">Script</a><a href="mailto:a@site.test">Mail</a><a href="/next?a=1#part"></a>
<script>var x = 1;</script><button>Buy</button><div hidden>Hidden</div><div aria-hidden="true">Also hidden</div>
<p>""" + b"Filler text. " * 40 + b"""</p>
</main>
<footer>Legal <a href="/legal">terms</a></footer>
</body></html>"""


class Outputs(unittest.TestCase):
    def setUp(self):
        self.document = render.Document(PAGE, "https://site.test/dir/page", "utf-8")

    def test_text_has_no_markdown_syntax_and_no_link_targets(self):
        text = self.document.text()
        self.assertTrue(text.startswith("Heading\n\nRead the next page or another site.\n\nOne\nTwo\n\na\tb\n\nx  = 1\n  y\n\nScriptMail\n\nFiller text."), text[:120])
        for mark in ("#", "](", "```", "| ", "- One"):
            self.assertNotIn(mark, text)
        self.assertNotIn("Hidden", text)
        self.assertNotIn("Buy", text)

    def test_only_main_content(self):
        self.assertNotIn("Legal", self.document.markdown(True))
        self.assertNotIn("Legal", self.document.text(True))
        # <nav> and <footer> are dropped from the full page too.
        self.assertTrue(self.document.markdown(False).startswith("# Heading"))
        body = b"<html><body><p>" + b"Outside the main element. " * 20 + b"</p><main><p>Short</p></main></body></html>"
        document = render.Document(body, "https://site.test/", "utf-8")
        self.assertIn("Outside the main element.", document.markdown(True), "a <main> with less than half of the text is not used")
        self.assertIn("Outside the main element.", document.clean_html(True))
        two = render.Document(b"<html><body><article><p>" + b"One. " * 50 + b"</p></article><article><p>Two</p></article></body></html>", "https://site.test/", "utf-8")
        self.assertIn("Two", two.markdown(True), "two <article> elements: the whole page is used")

    def test_clean_html(self):
        html = self.document.clean_html()
        self.assertTrue(html.startswith("<main>") and html.endswith("</main>"), html[:60])
        self.assertIn('<a href="https://site.test/next?a=1#part" title="Next">the next page</a>', html)
        self.assertIn('<td colspan="2">a</td><td rowspan="1">b</td>', html)
        self.assertIn('<img src="https://site.test/a.png" alt="First">', html)
        self.assertIn('<img alt="Second" src="https://site.test/b-1x.png">', html)
        self.assertIn('<img src="https://site.test/lazy.png">', html)
        self.assertIn("<a>Script</a>", html, "a script address is removed")
        self.assertIn('<a href="mailto:a@site.test">Mail</a>', html)
        for gone in ("<!--", "<script", "<button", "Hidden", "class=", "onclick", "style=", "target=", "data:image", "srcset"):
            self.assertNotIn(gone, html)
        whole = self.document.clean_html(False)
        self.assertTrue(whole.startswith("<body>"), whole[:60])
        self.assertNotIn("Menu", whole)
        self.assertNotIn("Legal", whole)

    def test_clean_html_keeps_content_after_html(self):
        document = render.Document(b"<html><body><p>Post</p></body></html><template><p>A reply</p></template>", "https://site.test/", "utf-8")
        self.assertEqual(document.clean_html(), "<body><p>Post</p></body>\n<template><p>A reply</p></template>")

    def test_links(self):
        self.assertEqual(self.document.links(), [
            {"url": "https://site.test/menu", "text": "Menu"},
            {"url": "https://site.test/next?a=1#part", "text": "the next page"},
            {"url": "https://else.test/", "text": "another site"},
            {"url": "https://site.test/legal", "text": "terms"},
        ])

    def test_images(self):
        self.assertEqual(self.document.images(), [
            {"url": "https://site.test/a.png", "alt": "First"},
            {"url": "https://site.test/b-1x.png", "alt": "Second"},
            {"url": "https://site.test/lazy.png", "alt": ""},
        ])

    def test_metadata(self):
        self.assertEqual(self.document.metadata(), {
            "title": "The title",
            "description": "A short description",
            "canonical": "https://site.test/canonical",
            "lang": "en-GB",
            "site_name": "The Site",
            "published_time": "2026-01-02T03:04:05Z",
            "modified_time": "2026-02-03T04:05:06Z",
            "open_graph": {"og:title": "OG title", "og:site_name": "The Site"},
            "twitter": {"twitter:card": "summary"},
        })

    def test_metadata_of_a_page_without_tags(self):
        metadata = render.Document(b"<p>Text</p>", "https://site.test/", "utf-8").metadata()
        self.assertEqual(metadata, render.empty_metadata())

    def test_a_page_that_does_not_parse_is_empty(self):
        for body in (b"", b"  \n", b"<!-- only a comment -->"):
            with self.subTest(body):
                document = render.Document(body, "https://site.test/", None)
                self.assertEqual((document.title, document.markdown(), document.links(), document.clean_html()), ("", "", [], "<body></body>"))


if __name__ == "__main__":
    unittest.main()
