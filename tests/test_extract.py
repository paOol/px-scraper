"""The extractors.

The pages in tests/fixtures/ are live pages, saved on 2026-12-03 (see each .json file):

- reddit_www: a thread page from www.reddit.com, after the solver passed the JavaScript check
- reddit_more: the answer of www.reddit.com to one "more replies" request of that thread page
- reddit_check: the JavaScript check that www.reddit.com sent first
- reddit_block: Reddit's block page, with HTTP 403
- zillow_listing: a listing page
- amazon_product: a product page, from the Safari route
- amazon_block: Amazon's "continue shopping" page, which it sent to the browser route on another request
- amazon_checkpoint: Amazon's second "continue shopping" page, at /checkpoint/continue, which it sent to
  the Chrome route after a redirect. Its token is replaced with a placeholder.
- amazon_withheld: the product page that Amazon sent to the Slackbot route. It has no price block.

In each Amazon page, the delivery city is replaced with "Example City" and the ZIP code with 00000.

The other pages in this file are NOT live pages. They are written by hand from the documented
structure of each site: Reddit's JSON answer, an old.reddit page, a small www.reddit.com page with
its "more replies" answers, an Amazon product page with the older detail tables, a Zillow page with
the older data layout, and a PerimeterX block page.
On 2026-12-03, Reddit's JSON endpoint answered HTTP 403 and old.reddit sent its login page, so there
is no live page for those two.
"""

import json
import os
import re
import unittest
from unittest import mock

from app import blocks, challenge, errors, extract, fetch, render
from app.config import settings
from app.extract import amazon, generic, reddit, zillow

from .capture import load


def html_page(body, url):
    body = body.encode() if isinstance(body, str) else body
    return fetch.Page(url, 200, "text/html", "utf-8", body, document=render.Document(body, url, "utf-8"))


def json_page(data, url):
    return fetch.Page(url, 200, "application/json", "utf-8", json.dumps(data).encode())


def count(comments):
    return sum(1 + count(comment["replies"]) for comment in comments)


# MARK: Reddit

THREAD_URL = "https://www.reddit.com/r/test/comments/abc123/a_thread/"
THREAD_JSON = [
    {"kind": "Listing", "data": {"children": [{"kind": "t3", "data": {
        "id": "abc123", "subreddit": "test", "title": "A thread", "author": "poster", "created_utc": 1767225600.0, "score": 10, "upvote_ratio": 0.91,
        "num_comments": 46, "link_flair_text": "Flair", "over_18": False, "url": THREAD_URL, "permalink": "/r/test/comments/abc123/a_thread/",
        "selftext": "Post body with [a link](https://example.com/).", "is_self": True}}]}},
    {"kind": "Listing", "data": {"children": [
        {"kind": "t1", "data": {"id": "c1", "author": "alice", "body": "First\n\nSecond paragraph", "score": 5, "created_utc": 1767225700.0, "replies": {
            "kind": "Listing", "data": {"children": [
                {"kind": "t1", "data": {"id": "c2", "author": "bob", "body": "A reply", "score": 2, "created_utc": 1767225800.0, "replies": ""}},
                {"kind": "more", "data": {"count": 3, "children": ["c3", "c4", "c5"]}}]}}}},
        {"kind": "t1", "data": {"id": "c6", "author": "[deleted]", "body": "[removed]", "score": 1, "created_utc": 1767225900.0, "replies": ""}},
        {"kind": "more", "data": {"count": 40, "children": []}}]}},
]
THREAD_OLD = """<html><head><title>A thread : test</title></head><body>
<div class="content"><div id="siteTable" class="sitetable linklisting">
<div class="thing id-t3_abc123 odd link self" id="thing_t3_abc123" data-fullname="t3_abc123" data-author="poster" data-subreddit="test"
 data-timestamp="1767225600000" data-permalink="/r/test/comments/abc123/a_thread/" data-domain="self.test" data-url="/r/test/comments/abc123/a_thread/"
 data-comments-count="46" data-score="10" data-nsfw="false">
<div class="entry unvoted"><div class="top-matter"><p class="title"><a class="title may-blank" href="/r/test/comments/abc123/a_thread/">A thread</a>
<span class="linkflairlabel" title="Flair">Flair</span></p></div>
<div class="expando"><form class="usertext"><div class="usertext-body may-blank-within md-container"><div class="md"><p>Post body with <a href="https://example.com/">a link</a>.</p></div></div></form></div>
</div></div></div></div>
<div class="side"><div class="linkinfo"><div class="score"><span class="number">10</span> <span class="word">points</span> (91% upvoted)</div></div></div>
<div class="commentarea"><div class="sitetable nestedlisting" id="siteTable_t3_abc123">
<div class="thing id-t1_c1 noncollapsed comment" data-fullname="t1_c1" data-author="alice">
 <div class="entry unvoted"><p class="tagline"><a class="author">alice</a> <span class="score dislikes" title="4">4 points</span><span class="score unvoted" title="5">5 points</span><span class="score likes" title="6">6 points</span>
  <time datetime="2026-01-01T00:01:40+00:00">1 minute ago</time></p>
  <form class="usertext"><div class="usertext-body may-blank-within md-container"><div class="md"><p>First</p><p>Second paragraph</p></div></div></form></div>
 <div class="child"><div class="sitetable listing" id="siteTable_t1_c1">
  <div class="thing id-t1_c2 noncollapsed comment" data-fullname="t1_c2" data-author="bob">
   <div class="entry unvoted"><p class="tagline"><span class="score unvoted" title="2">2 points</span> <time datetime="2026-01-01T00:03:20+00:00">now</time></p>
    <form class="usertext"><div class="usertext-body"><div class="md"><p>A reply</p></div></div></form></div>
   <div class="child"></div></div>
  <div class="thing id-t1_c9 morechildren" data-fullname="t1_c9"><div class="entry"><span class="morecomments"><a>load more comments<span class="gray">&nbsp;(3 replies)</span></a></span></div></div>
 </div></div>
</div>
<div class="thing id-t1_c6 noncollapsed comment deleted" data-fullname="t1_c6">
 <div class="entry unvoted"><p class="tagline"><em>[deleted]</em> <time datetime="2026-01-01T00:05:00+00:00">now</time></p>
  <form class="usertext"><div class="usertext-body"><div class="md"><p>[removed]</p></div></div></form></div><div class="child"></div></div>
<div class="thing id-t1_cz morechildren"><div class="entry"><span class="morecomments"><a>load more comments<span class="gray">&nbsp;(40 replies)</span></a></span></div></div>
</div></div></body></html>"""
THREAD_MARKDOWN = """# A thread

r/test · u/poster · 10 points · 46 comments · 2026-01-01

Post body with [a link](https://example.com/).

## Comments

- **alice** (5): First

  Second paragraph
  - **bob** (2): A reply
- **[deleted]** (1): [removed]

43 more comments are not shown."""

# A www page in the structure of the live one, and the answers to its requests for more comments.
SITE = "https://www.reddit.com"
MORE = "/svc/shreddit/more-comments/test/t3_abc123"
BRANCH = "/r/test/comments/abc123/comment/c4/?force-legacy-sct=1"


def www_comment(name, author, parent=None, depth=0, inside=""):
    above = f' parentid="t1_{parent}"' if parent else ""
    return (f'<shreddit-comment author="{author}" thingid="t1_{name}" depth="{depth}"{above} score="3" created="2026-01-01T00:01:40.000000+0000">'
            f'<div slot="comment"><p>Text of {name}</p></div>{inside}</shreddit-comment>')


def more_replies(src, cursor, slot=' slot="children"'):
    # The link inside is what a reader without JavaScript gets. It is not a request.
    return (f'<faceplate-partial loading="action" src="{src}" method="post"{slot}><input type="hidden" name="cursor" value="{cursor}">'
            f'<a slot="children" href="/r/test/comments/abc123/comment/c1/">more replies</a></faceplate-partial>')


THREAD_WWW = (
    '<html><body><shreddit-post id="t3_abc123" subreddit-name="test" post-title="A thread" author="poster" comment-count="9" score="10" upvote-ratio="0.91" '
    'permalink="/r/test/comments/abc123/a_thread/" created-timestamp="2026-01-01T00:00:00.000000+0000" post-type="text"><div slot="text-body"><p>Body</p></div></shreddit-post>'
    "<shreddit-comment-tree>" + www_comment("c1", "alice", inside=more_replies(MORE + "?startingDepth=1&amp;commentParentPositions=0", "cursor-1"))
    + www_comment("c2", "bob") + more_replies(MORE + "?top-level=1", "cursor-top", "") + "</shreddit-comment-tree></body></html>")
ANSWERS = {
    # Replies to c1. The replies to c4 are too deep for this path: a link leads to the page of c4. More replies to c1 follow.
    SITE + MORE + "?startingDepth=1&commentParentPositions=0": "<div>" + www_comment("c3", "carol", "c1", 1, www_comment(
        "c4", "dave", "c3", 2, f'<a slot="children" href="{BRANCH}">more replies</a><a slot="more-comments-permalink" href="{BRANCH}">more replies</a>'))
    + more_replies(MORE + "?startingDepth=1&amp;commentPositionOffset=1&amp;commentParentPositions=0", "cursor-2") + "</div>",
    # More top comments. c2 is in the tree already. The parent of c8 is not in the tree. No other address is a request for comments.
    SITE + MORE + "?top-level=1": "<div>" + www_comment("c2", "bob") + www_comment("c5", "erin") + www_comment("c8", "ghost", "c0", 1)
    + more_replies("https://other.test" + MORE + "?top-level=1", "x", "") + more_replies("//other.test" + MORE, "x", "") + more_replies("/svc/shreddit/hover-card/abc", "x", "")
    + more_replies("/api/v1/me", "x") + '<faceplate-partial src="/svc/shreddit/more-comments/test/t3_abc123?no-cursor=1"></faceplate-partial>'
    + '<a slot="children" href="/r/test/comments/zzz999/comment/c9/">more replies</a><a slot="children" href="https://other.test/r/test/comments/abc123/comment/c9/">more replies</a>'
    + '<a slot="children" href="/r/test/comments/abc123/a_thread/">more replies</a><a href="/r/test/comments/abc123/comment/c5/">permalink</a></div>',
    # The page of c4 counts the depth from c4.
    SITE + BRANCH: "<html><body><shreddit-comment-tree>" + www_comment("c4", "dave", "c3", 0, www_comment("c6", "frank", "c4", 1)) + "</shreddit-comment-tree></body></html>",
    SITE + MORE + "?startingDepth=1&commentPositionOffset=1&commentParentPositions=0": "<div>" + www_comment("c7", "grace", "c1", 1) + "</div>",
}


class Answers:
    """In the place of scrape.Followups: it answers each request from a table, and it keeps what was sent."""

    def __init__(self, table):
        self.table, self.sent = table, []

    def cookie(self, name):
        return {"csrf_token": "token-1"}.get(name)

    def load(self, method, address, form=None, headers=None):
        self.sent.append((method, address, form, headers))
        answer = self.table.get(address)
        if isinstance(answer, Exception):
            raise answer
        # Reddit answers an unknown cursor with an empty body.
        return html_page(answer, address) if answer else fetch.Page(address, 200, "text/vnd.reddit.partial+html", "utf-8", b"")


def shape(comments):
    """The tree as (id, depth, replies), to compare."""
    return [(comment["id"], comment["depth"], shape(comment["replies"])) for comment in comments]


class Reddit(unittest.TestCase):
    def setUp(self):
        # No wait between two requests for more comments.
        patch = mock.patch.object(reddit, "PAUSE", 0)
        patch.start()
        self.addCleanup(patch.stop)

    def test_match(self):
        for url in ["https://www.reddit.com/r/test/comments/abc123/a_thread/", "https://reddit.com/r/test/comments/abc123", "https://old.reddit.com/r/test/comments/abc123/a_thread/c1/",
                    "https://new.reddit.com/comments/abc123", "https://np.reddit.com/r/test/comments/ABC123/x/", "https://m.reddit.com/comments/abc123/", "https://redd.it/abc123",
                    "https://www.reddit.com/user/someone/comments/abc123/a_post/", "https://www.reddit.com/r/test/s/AbCdEf123"]:
            with self.subTest(url):
                self.assertTrue(reddit.match(url))
        for url in ["https://www.reddit.com/r/test/", "https://www.reddit.com/r/test/top/", "https://www.reddit.com/user/someone/", "https://redd.it/", "https://i.redd.it/abc123.jpg",
                    "https://notreddit.com/r/test/comments/abc123/", "https://www.reddit.com.evil.test/comments/abc123/", "https://example.com/comments/abc123"]:
            with self.subTest(url):
                self.assertFalse(reddit.match(url))

    def test_plan(self):
        expected = ["https://www.reddit.com/comments/abc123.json?raw_json=1&limit=500", "https://old.reddit.com/comments/abc123/?limit=500", "https://www.reddit.com/comments/abc123/"]
        for url in ["https://www.reddit.com/r/test/comments/abc123/a_thread/?utm_source=share", "https://redd.it/abc123", "https://np.reddit.com/r/test/comments/ABC123/x/"]:
            with self.subTest(url):
                self.assertEqual(reddit.plan(url), expected)
        share = "https://www.reddit.com/r/test/s/AbCdEf123"
        self.assertEqual((reddit.indirect(share), reddit.direct(share), reddit.indirect(THREAD_URL), reddit.direct(THREAD_URL)), (True, False, False, True))

    def test_json_answer(self):
        data = reddit.extract(json_page(THREAD_JSON, "https://www.reddit.com/comments/abc123.json?raw_json=1&limit=500"))
        self.assertEqual({name: value for name, value in data.items() if name != "comments"}, {
            "id": "abc123", "subreddit": "test", "title": "A thread", "author": "poster", "created_utc": 1767225600, "score": 10, "upvote_ratio": 0.91,
            "num_comments": 46, "flair": "Flair", "over_18": False, "url": THREAD_URL, "permalink": THREAD_URL,
            "selftext": "Post body with [a link](https://example.com/).", "is_self": True, "more_comments": 43})
        self.assertEqual(data["comments"], [
            {"id": "c1", "author": "alice", "body": "First\n\nSecond paragraph", "score": 5, "created_utc": 1767225700, "depth": 0, "replies": [
                {"id": "c2", "author": "bob", "body": "A reply", "score": 2, "created_utc": 1767225800, "depth": 1, "replies": []}]},
            {"id": "c6", "author": "[deleted]", "body": "[removed]", "score": 1, "created_utc": 1767225900, "depth": 0, "replies": []}])
        self.assertEqual(reddit.markdown(data), THREAD_MARKDOWN)
        self.assertEqual(reddit.text(data), THREAD_MARKDOWN.replace("# ", "").replace("- **", "").replace("** (", " (").replace("#", ""))
        self.assertEqual(reddit.canonical(data), THREAD_URL)
        self.assertEqual(reddit.metadata(data), {"title": "A thread", "canonical": THREAD_URL, "site_name": "Reddit", "published_time": "2026-01-01T00:00:00Z"})

    def test_json_that_is_not_a_thread(self):
        for answer in [{"message": "Forbidden", "error": 403}, [], [{"data": {"children": []}}, {"data": {"children": []}}], {"kind": "Listing", "data": {"children": []}}]:
            with self.subTest(answer):
                self.assertIsNone(reddit.extract(json_page(answer, "https://www.reddit.com/comments/abc123.json")))
        self.assertIsNone(reddit.extract(fetch.Page("https://www.reddit.com/comments/abc123.json", 200, "application/json", "utf-8", b"<html>not json")))

    def test_old_reddit_page(self):
        data = reddit.extract(html_page(THREAD_OLD, "https://old.reddit.com/comments/abc123/?limit=500"))
        expected = reddit.extract(json_page(THREAD_JSON, "https://www.reddit.com/comments/abc123.json"))
        # The page gives the same thread as the JSON answer. The old page has no author on a deleted comment, and no score.
        expected["comments"][1].update(author=None, score=None)
        self.assertEqual(data, expected)

    def test_live_www_page(self):
        data = reddit.extract(load("reddit_www"))
        self.assertEqual({name: value for name, value in data.items() if name not in ("comments", "selftext")}, {
            "id": "z1c9z", "subreddit": "IAmA", "title": "I am Barack Obama, President of the United States -- AMA", "author": "PresidentObama",
            "created_utc": 1346270496, "score": 216186, "upvote_ratio": 0.82, "num_comments": 22715, "flair": None, "over_18": False,
            "url": "https://www.reddit.com/r/IAmA/comments/z1c9z/i_am_barack_obama_president_of_the_united_states/",
            "permalink": "https://www.reddit.com/r/IAmA/comments/z1c9z/i_am_barack_obama_president_of_the_united_states/", "is_self": True, "more_comments": 22690})
        self.assertTrue(data["selftext"].startswith("Hi, I’m Barack Obama, President of the United States. Ask me anything."))
        self.assertEqual((len(data["comments"]), count(data["comments"])), (15, 25))
        first = data["comments"][0]
        self.assertEqual((first["id"], first["author"], first["score"], first["created_utc"], first["depth"]), ("c60mmaf", "gobearss", 1556, 1346270719, 0))
        self.assertEqual(first["body"], "How do you balance family life and hobbies with, well, being the POTUS?")
        reply = first["replies"][0]
        self.assertEqual((reply["id"], reply["author"], reply["depth"]), ("c60nmtc", "PresidentObama", 1))
        self.assertTrue(reply["body"].startswith("It's hard - truthfully the main thing other than work"))
        markdown = reddit.markdown(data)
        self.assertTrue(markdown.startswith("# I am Barack Obama, President of the United States -- AMA\n\nr/IAmA · u/PresidentObama · 216186 points · 22715 comments · 2012-08-29\n\nHi, I’m"))
        self.assertIn("\n## Comments\n\n- **gobearss** (1556): How do you balance family life", markdown)
        self.assertIn("\n  - **PresidentObama** (2951): It's hard", markdown)
        self.assertTrue(markdown.endswith("22690 more comments are not shown."))

    def test_more_comments_of_the_www_page(self):
        page = html_page(THREAD_WWW, SITE + "/r/test/comments/abc123/a_thread/")
        data = reddit.extract(page)
        self.assertEqual((shape(data["comments"]), data["num_comments"], data["more_comments"]), ([("c1", 0, []), ("c2", 0, [])], 9, 7))
        client, clock = Answers(ANSWERS), mock.Mock()
        with mock.patch.object(reddit, "time", clock), mock.patch.object(reddit, "PAUSE", 0.25):
            self.assertIsNone(reddit.expand(page, data, client, 10))
        form = {"cursor": "cursor-1", "csrf_token": "token-1"}
        # Page order: the two requests of the page, then the requests of each answer.
        self.assertEqual(client.sent, [
            ("POST", SITE + MORE + "?startingDepth=1&commentParentPositions=0", form, reddit.PARTIAL),
            ("POST", SITE + MORE + "?top-level=1", {**form, "cursor": "cursor-top"}, reddit.PARTIAL),
            ("GET", SITE + BRANCH, None, None),
            ("POST", SITE + MORE + "?startingDepth=1&commentPositionOffset=1&commentParentPositions=0", {**form, "cursor": "cursor-2"}, reddit.PARTIAL)])
        self.assertEqual(clock.sleep.call_args_list, [mock.call(0.25)] * 3, "a wait before each request but the first")
        self.assertEqual(shape(data["comments"]), [("c1", 0, [("c3", 1, [("c4", 2, [("c6", 3, [])])]), ("c7", 1, [])]), ("c2", 0, []), ("c5", 0, [])])
        self.assertEqual(data["more_comments"], 2)
        reply = data["comments"][0]["replies"][0]
        self.assertEqual(reply, {"id": "c3", "author": "carol", "body": "Text of c3", "score": 3, "created_utc": 1767225700, "depth": 1, "replies": reply["replies"]})
        self.assertIn("- **alice** (3): Text of c1\n  - **carol** (3): Text of c3\n    - **dave** (3): Text of c4\n      - **frank** (3): Text of c6\n  - **grace** (3): Text of c7\n- **bob**", reddit.markdown(data))
        self.assertTrue(reddit.markdown(data).endswith("\n\n2 more comments are not shown."))

    def test_more_comments_stop_at_the_limit(self):
        page = html_page(THREAD_WWW, SITE + "/r/test/comments/abc123/a_thread/")
        for limit, sent, tree in [(1, 1, [("c1", 0, [("c3", 1, [("c4", 2, [])])]), ("c2", 0, [])]), (2, 2, [("c1", 0, [("c3", 1, [("c4", 2, [])])]), ("c2", 0, []), ("c5", 0, [])])]:
            with self.subTest(limit):
                data, client = reddit.extract(page), Answers(ANSWERS)
                self.assertIsNone(reddit.expand(page, data, client, limit))
                self.assertEqual((len(client.sent), shape(data["comments"]), data["more_comments"]), (sent, tree, 9 - count(data["comments"])))
        # A thread with no "more replies" element sends no request.
        bare = html_page(re.sub(r"<faceplate-partial.*?</faceplate-partial>", "", THREAD_WWW), SITE + "/r/test/comments/abc123/a_thread/")
        data, client = reddit.extract(bare), Answers(ANSWERS)
        self.assertEqual((reddit.expand(bare, data, client, 10), client.sent, data["more_comments"]), (None, [], 7))
        # Without the elements around them, the two links to the page of c1 are requests. The same request is sent one time.
        twice = html_page(THREAD_WWW.replace("faceplate-partial", "div"), SITE + "/r/test/comments/abc123/a_thread/")
        data, client = reddit.extract(twice), Answers(ANSWERS)
        self.assertEqual((reddit.expand(twice, data, client, 10), client.sent), (None, [("GET", SITE + "/r/test/comments/abc123/comment/c1/", None, None)]))

    def test_more_comments_stop_at_the_first_request_that_fails(self):
        page = html_page(THREAD_WWW, SITE + "/r/test/comments/abc123/a_thread/")
        data, client = reddit.extract(page), Answers({**ANSWERS, SITE + MORE + "?top-level=1": errors.Blocked("could not load the page: HTTP 429", 429)})
        self.assertEqual(reddit.expand(page, data, client, 10), "comment request 2 failed, and no more were sent: could not load the page: HTTP 429")
        self.assertEqual((len(client.sent), shape(data["comments"]), data["more_comments"]), (2, [("c1", 0, [("c3", 1, [("c4", 2, [])])]), ("c2", 0, [])], 5))
        # An answer without comments is not a failure.
        data, client = reddit.extract(page), Answers({})
        self.assertEqual((reddit.expand(page, data, client, 10), len(client.sent), data["more_comments"]), (None, 2, 7))

    def test_more_comments_come_only_from_the_www_page(self):
        for page in [json_page(THREAD_JSON, "https://www.reddit.com/comments/abc123.json"), html_page(THREAD_OLD, "https://old.reddit.com/comments/abc123/?limit=500")]:
            with self.subTest(page.kind):
                data, client = reddit.extract(page), Answers(ANSWERS)
                self.assertEqual((reddit.expand(page, data, client, 10), client.sent, data["more_comments"]), (reddit.NO_EFFECT, [], 43))
                data["more_comments"] = 0
                self.assertIsNone(reddit.expand(page, data, client, 10), "no warning for a thread that is complete")

    def test_live_answer_with_more_comments(self):
        page, answer = load("reddit_www"), load("reddit_more")
        data = reddit.extract(page)
        requests = reddit.requests_in(page.document, page.url, data["id"])
        self.assertEqual((len(requests), {method for method, _, _ in requests}), (25, {"POST"}), "24 comments with more replies, and the next top comments")
        self.assertEqual(requests[6][1], answer.url, "the saved answer is for the request of the seventh element")
        self.assertEqual(requests[-1][1], "https://www.reddit.com/svc/shreddit/more-comments/IAmA/t3_z1c9z?top-level=1&comments-remaining=76&commentPositionOffset=15")
        client = Answers({answer.url: answer.body})
        self.assertIsNone(reddit.expand(page, data, client, 7))
        self.assertEqual([sent[:2] for sent in client.sent], [request[:2] for request in requests[:7]])
        self.assertEqual((client.sent[6][2], client.sent[6][3]), ({"cursor": requests[6][2], "csrf_token": "token-1"}, reddit.PARTIAL))
        self.assertEqual((count(data["comments"]), data["more_comments"]), (34, 22681))
        asked = data["comments"][2]
        self.assertEqual((asked["id"], asked["author"], len(asked["replies"])), ("c60mmg8", "FifthSurprise", 1))
        reply = asked["replies"][0]
        self.assertEqual((reply["id"], reply["author"], reply["score"], reply["created_utc"], reply["depth"]), ("c60n8iu", "PresidentObama", 2165, 1346272559, 1))
        self.assertTrue(reply["body"].startswith("The decision to surge our forces in afghanistan."))
        self.assertEqual([(below["id"], below["depth"]) for below in reply["replies"]],
                         [(name, 2) for name in ("c60nj24", "c60rwgt", "c610s4w", "c60nbb4", "c60tzvz", "c60njuo", "c60nnlr", "c60nqku")])
        self.assertIn("\n- **FifthSurprise** (", reddit.markdown(data))
        self.assertIn("\n  - **PresidentObama** (2165): The decision to surge", reddit.markdown(data))
        self.assertIn("\n    - **mrautomatic17** (1311): Get us out of there.", reddit.markdown(data))
        # The answer has its own "more replies" elements: 3 in replies, 1 for more replies to the first reply, and 1 for more replies to the comment.
        further = reddit.requests_in(answer.document, page.url, data["id"])
        self.assertEqual((len(further), {method for method, _, _ in further}, len(set(further) - set(requests))), (5, {"POST"}, 5))

    def test_live_javascript_check(self):
        page = load("reddit_check")
        self.assertIsNone(reddit.extract(page))
        self.assertEqual((page.status, page.document.markdown(), blocks.marker(page.body)), (200, "", None), "a page with scripts and no text goes to the solver")

    @unittest.skipUnless(os.path.exists(settings.challenge_bin), "needs the solver binary: run the tests in the image")
    def test_solver_passes_the_live_javascript_check(self):
        page = load("reddit_check")
        step = challenge.run_scripts(page.url, page.decoded())
        self.assertEqual(step["method"], "GET")
        # The script doubles a token, and the form sends the answer with the hidden fields of the page.
        self.assertRegex(step["url"], r"^https://www\.reddit\.com/r/IAmA/comments/z1c9z/i_am_barack_obama_president_of_the_united_states/\?solution=([0-9a-f]{16})\1&js_challenge=1&jsc_token=[0-9a-f]+")

    def test_live_block_page(self):
        page = load("reddit_block")
        self.assertEqual((page.status, blocks.refused(page.status), blocks.marker(page.body)), (403, True, "Reddit"))
        self.assertIsNone(reddit.extract(page))
        self.assertIsNone(blocks.marker(load("reddit_www").body), "a normal page has no block marker")


# MARK: Amazon

PRODUCT = """<html lang="en-us"><head><title>Amazon.com: Example Charger 20W : Electronics</title></head><body>
<div id="wayfinding-breadcrumbs_feature_div"><ul><li><a href="/b?node=1"> Electronics </a></li><li><span>›</span></li><li><a href="/b?node=2"> Chargers </a></li></ul></div>
<div id="ppd"><div id="centerCol">
<span id="productTitle" class="a-size-large">   Example Charger 20W, Compact Fast Charger   </span>
<a id="bylineInfo" href="/stores/Example">Visit the Example Store</a>
<span id="acrPopover" title="4.6 out of 5 stars"><a><span>4.6</span></a></span><span id="acrCustomerReviewText">12,345 ratings</span>
<div id="corePriceDisplay_desktop_feature_div"><span class="a-price priceToPay"><span class="a-offscreen">$1,019.99</span><span aria-hidden="true"><span class="a-price-symbol">$</span><span class="a-price-whole">1,019<span class="a-price-decimal">.</span></span><span class="a-price-fraction">99</span></span></span>
<span class="basisPrice">List Price: <span class="a-price a-text-price"><span class="a-offscreen">$1,299.00</span><span aria-hidden="true">$1,299.00</span></span></span></div>
<div id="feature-bullets"><ul><li><span class="a-list-item"> Fast: charges a phone to 50% in 25 minutes. </span></li><li><span class="a-list-item">Small: 45% smaller than the original.</span></li>
<li class="aok-hidden"><span class="a-list-item">Hidden item</span></li></ul></div>
</div><div id="rightCol"><div id="availability"><span class="a-size-medium a-color-success"> In Stock </span></div>
<div id="merchantInfoFeature_feature_div"><a id="sellerProfileTriggerId" href="/gp/help/seller">Example Direct</a></div></div></div>
<img id="landingImage" data-old-hires="https://m.media-amazon.com/images/I/old._AC_SL1500_.jpg" data-a-dynamic-image='{"https://m.media-amazon.com/images/I/a._AC_SX300_.jpg":[300,300],"https://m.media-amazon.com/images/I/a._AC_SX600_.jpg":[600,600]}'>
<script type="text/javascript">P.when('A').register("ImageBlockATF", function(A){ var data = { 'colorImages': { 'initial': [{"hiRes":"https://m.media-amazon.com/images/I/one._AC_SL1500_.jpg","thumb":"https://m.media-amazon.com/images/I/one._AC_US40_.jpg","large":"https://m.media-amazon.com/images/I/one._AC_.jpg"},{"hiRes":null,"large":"https://m.media-amazon.com/images/I/two._AC_.jpg"}]}, 'colorToAsin': {}}; return data; });</script>
<div id="productDescription"><p> A compact charger for phones and tablets. </p></div>
<table id="productDetails_techSpec_section_1"><tr><th> Brand </th><td> ‎Example </td></tr><tr><th>Wattage</th><td>‎20 watts</td></tr></table>
<table id="productDetails_detailBullets_sections1"><tr><th>ASIN</th><td>B0EXAMPLE1</td></tr><tr><th>Customer Reviews</th><td>4.6 out of 5 stars</td></tr></table>
<div id="detailBullets_feature_div"><ul><li><span class="a-list-item"><span class="a-text-bold">Item Weight ‏ : ‎</span> <span>1.1 ounces</span></span></li></ul></div>
</body></html>"""
PRODUCT_DE = """<html lang="de"><body><span id="productTitle">Beispiel Ladegerät</span><a id="bylineInfo">Marke: Beispiel</a>
<span id="acrPopover" title="4,6 von 5 Sternen"></span><span id="acrCustomerReviewText">(1.234)</span>
<div id="corePrice_feature_div"><span class="a-price"><span class="a-offscreen">1.234,56 €</span></span></div>
<div id="availability"><span>Auf Lager</span></div></body></html>"""


class Amazon(unittest.TestCase):
    def test_match(self):
        for url in ["https://www.amazon.com/dp/B0EXAMPLE1", "https://amazon.com/dp/B0EXAMPLE1/", "https://www.amazon.com/Some-Product-Name/dp/B0EXAMPLE1/ref=sr_1_1?keywords=x",
                    "https://www.amazon.com/gp/product/B0EXAMPLE1", "https://www.amazon.com/gp/aw/d/B0EXAMPLE1?psc=1", "https://www.amazon.co.uk/dp/B0EXAMPLE1",
                    "https://www.amazon.de/dp/B0EXAMPLE1", "https://www.amazon.com.mx/dp/B0EXAMPLE1", "https://www.amazon.co.jp/dp/B0EXAMPLE1", "https://www.amazon.in/dp/b0example1"]:
            with self.subTest(url):
                self.assertTrue(amazon.match(url))
        for url in ["https://www.amazon.com/", "https://www.amazon.com/s?k=charger", "https://www.amazon.com/dp/SHORT", "https://www.amazon.com/dp/B0EXAMPLE12",
                    "https://www.amazon.example/dp/B0EXAMPLE1", "https://amazon.com.evil.test/dp/B0EXAMPLE1", "https://aws.amazon.com/dp/B0EXAMPLE1",
                    "https://www.notamazon.com/dp/B0EXAMPLE1"]:
            with self.subTest(url):
                self.assertFalse(amazon.match(url))

    def test_plan_drops_tracking_parameters(self):
        self.assertEqual(amazon.plan("https://www.amazon.com/Some-Product-Name/dp/B0EXAMPLE1/ref=sr_1_1?keywords=x&tag=abc"), ["https://www.amazon.com/dp/B0EXAMPLE1"])
        self.assertEqual(amazon.plan("https://WWW.Amazon.DE/gp/product/b0example1"), ["https://www.amazon.de/dp/B0EXAMPLE1"])

    def test_product_page(self):
        data = amazon.extract(html_page(PRODUCT, "https://www.amazon.com/dp/B0EXAMPLE1"))
        self.assertEqual(data, {
            "asin": "B0EXAMPLE1",
            "url": "https://www.amazon.com/dp/B0EXAMPLE1",
            "title": "Example Charger 20W, Compact Fast Charger",
            "brand": "Example",
            "price": {"amount": 1019.99, "currency": "USD", "display": "$1,019.99"},
            "list_price": {"amount": 1299.0, "currency": "USD", "display": "$1,299.00"},
            "availability": "In Stock",
            "rating": 4.6,
            "review_count": 12345,
            "bullets": ["Fast: charges a phone to 50% in 25 minutes.", "Small: 45% smaller than the original."],
            "description": "A compact charger for phones and tablets.",
            "images": ["https://m.media-amazon.com/images/I/one._AC_SL1500_.jpg", "https://m.media-amazon.com/images/I/two._AC_.jpg"],
            "categories": ["Electronics", "Chargers"],
            "details": {"Brand": "Example", "Wattage": "20 watts", "ASIN": "B0EXAMPLE1", "Customer Reviews": "4.6 out of 5 stars", "Item Weight": "1.1 ounces"},
            "seller": "Example Direct",
        })
        markdown = amazon.markdown(data)
        self.assertTrue(markdown.startswith("# Example Charger 20W, Compact Fast Charger\n\n- Price: $1,019.99\n- List price: $1,299.00\n- Brand: Example\n"
                                            "- Rating: 4.6 out of 5 (12,345 reviews)\n- Availability: In Stock\n- Seller: Example Direct\n- ASIN: B0EXAMPLE1\n"
                                            "- Categories: Electronics > Chargers\n\n## About this item\n\n- Fast: charges"), markdown)
        self.assertIn("\n## Details\n\n- Brand: Example\n", markdown)
        text = amazon.text(data)
        self.assertTrue(text.startswith("Example Charger 20W, Compact Fast Charger\n\nPrice: $1,019.99\n"))
        self.assertNotIn("#", text)

    def test_decimal_mark_of_the_domain(self):
        data = amazon.extract(html_page(PRODUCT_DE, "https://www.amazon.de/dp/B0EXAMPLE1"))
        self.assertEqual(data["price"], {"amount": 1234.56, "currency": "EUR", "display": "1.234,56 €"})
        self.assertEqual((data["rating"], data["review_count"], data["brand"], data["availability"]), (4.6, 1234, "Beispiel", "Auf Lager"))
        self.assertEqual((data["list_price"], data["bullets"], data["images"], data["details"], data["seller"]), (None, [], [], {}, None), "a missing field is null or empty")
        for display, ending, expected in [("$19.99", "com", (19.99, "USD")), ("£1,019.00", "co.uk", (1019.0, "GBP")), ("19,99 €", "fr", (19.99, "EUR")),
                                          ("￥1,980", "co.jp", (1980.0, "JPY")), ("$25.00", "ca", (25.0, "CAD")), ("₹1,499.00", "in", (1499.0, "INR")),
                                          ("R$ 1.299,90", "com.br", (1299.9, "BRL")), ("1 234,50 kr", "se", (1234.5, "SEK"))]:
            with self.subTest(display):
                found = amazon.price(display, ending)
                self.assertEqual((found["amount"], found["currency"], found["display"]), (*expected, display))

    def test_price_candidates(self):
        base = '<span id="productTitle">Product</span>'
        for markup, display in [
            ('<span id="price_inside_buybox"> $7.50 </span>', "$7.50"),
            ('<span class="a-price priceToPay"><span class="a-offscreen"> </span><span aria-hidden="true"><span class="a-price-symbol">$</span><span class="a-price-whole">18<span class="a-price-decimal">.</span></span><span class="a-price-fraction">99</span></span></span>', "$18.99"),
            ('<form><input type="hidden" name="items[0.base][customerVisiblePrice][displayString]" value="$15.99"></form>', "$15.99"),
            ('<input type="hidden" id="twister-plus-price-data-price" value="12.34"><input type="hidden" id="twister-plus-price-data-price-unit" value="$">', "$12.34"),
            ('<div class="twister-plus-buying-options-price-data">{"desktop_buybox_group_1":[{"displayPrice":"$9.99","priceAmount":9.99}]}</div>', "$9.99"),
            ('<input type="hidden" id="attach-base-product-price" value="11.99"><input type="hidden" id="attach-base-product-currency-symbol" value="$">', "$11.99"),
            ('<span id="tp_price_block_total_price_ww" class="a-price"><span class="a-offscreen">$13.05</span></span>', "$13.05"),
            ('<div id="buybox"><span class="a-price a-text-price"><span class="a-offscreen">$30.00</span></span><span class="a-price"><span class="a-offscreen">$21.00</span></span></div>', "$21.00"),
        ]:
            with self.subTest(display):
                self.assertEqual(amazon.extract(html_page(base + markup, "https://www.amazon.com/dp/B0EXAMPLE1"))["price"]["display"], display)
        self.assertIsNone(amazon.extract(html_page(base, "https://www.amazon.com/dp/B0EXAMPLE1"))["price"])

    def test_image_candidates(self):
        base = '<span id="productTitle">Product</span>'
        old = amazon.extract(html_page(base + '<img id="landingImage" data-old-hires="https://m.media-amazon.com/old.jpg" data-a-dynamic-image="{}">', "https://www.amazon.com/dp/B0EXAMPLE1"))
        self.assertEqual(old["images"], ["https://m.media-amazon.com/old.jpg"])
        sizes = amazon.extract(html_page(base + """<img id="landingImage" data-a-dynamic-image='{"https://m.media-amazon.com/s.jpg":[300,300],"https://m.media-amazon.com/l.jpg":[600,600]}'>""", "https://www.amazon.com/dp/B0EXAMPLE1"))
        self.assertEqual(sizes["images"], ["https://m.media-amazon.com/l.jpg", "https://m.media-amazon.com/s.jpg"])
        # The list as JSON in a JavaScript string.
        script = """<script>var data = { 'colorImages': { 'initial': A.$.parseJSON('[{"hiRes":"https://m.media-amazon.com/hi.jpg","large":"https://m.media-amazon.com/lg.jpg","alt":"Maker\\'s"}]')}};</script>"""
        self.assertEqual(amazon.extract(html_page(base + script, "https://www.amazon.com/dp/B0EXAMPLE1"))["images"], ["https://m.media-amazon.com/hi.jpg"])

    def test_live_product_page(self):
        page = load("amazon_product")
        data = amazon.extract(page)
        self.assertEqual({name: data[name] for name in ("asin", "url", "title", "brand", "price", "list_price", "availability", "rating", "review_count", "seller", "description")}, {
            "asin": "B099F558S1", "url": "https://www.amazon.com/dp/B099F558S1", "title": "Anker 20W Nano Pro USB C Charger Block, Compact Fast Charger with PiQ 3.0",
            "brand": "Anker", "price": {"amount": 12.99, "currency": "USD", "display": "$12.99"}, "list_price": {"amount": 13.99, "currency": "USD", "display": "$13.99"},
            "availability": "In Stock", "rating": 4.8, "review_count": 25361, "seller": "AnkerDirect", "description": None})
        self.assertEqual(len(data["bullets"]), 5)
        self.assertEqual(data["bullets"][0], "Designed for iPhone: Provide full-speed 20W charging for the iPhone 16.")
        self.assertEqual((len(data["images"]), data["images"][0]), (6, "https://m.media-amazon.com/images/I/61drNXi5kFL._AC_SL1500_.jpg"))
        self.assertTrue(all(image.startswith("https://m.media-amazon.com/images/I/") and image.endswith("._AC_SL1500_.jpg") for image in data["images"]))
        self.assertEqual(data["categories"], ["Cell Phones & Accessories", "Accessories", "Chargers & Power Adapters", "Wall Chargers"])
        self.assertEqual(len(data["details"]), 10)
        self.assertEqual((data["details"]["Brand"], data["details"]["Connector Type"]), ("Anker", "USB Type C"))
        self.assertEqual(data["details"]["Compatible Phone Models"], "iPhone 18/17 Series/16/16 Plus/16 Pro/16 Pro Max, 15/14/13 Series, Galaxy, Pixel 4/3", "a long value is not there two times")
        self.assertTrue(amazon.markdown(data).startswith("# Anker 20W Nano Pro USB C Charger Block, Compact Fast Charger with PiQ 3.0\n\n- Price: $12.99\n- List price: $13.99\n- Brand: Anker\n"
                                                         "- Rating: 4.8 out of 5 (25,361 reviews)\n- Availability: In Stock\n- Seller: AnkerDirect\n- ASIN: B099F558S1\n"))
        self.assertIsNone(blocks.marker(page.body), "a normal page has no block marker")

    def test_live_block_page(self):
        page = load("amazon_block")
        self.assertEqual((page.status, blocks.marker(page.body)), (200, "Amazon"))
        self.assertIn("Click the button below to continue shopping", page.document.markdown(False))
        self.assertIsNone(amazon.extract(page), "a page without #productTitle has no data")
        with self.assertRaisesRegex(errors.Blocked, r"blocked by a bot check \(Amazon\)"):
            blocks.check_body(page.status, page.body)
        self.assertIsNone(blocks.marker(PRODUCT.encode() + b"<p>" + b"Product text. " * 100 + b"api-services-support@amazon.com</p>"), "a long page can contain the marker")

    def test_live_checkpoint_page(self):
        page = load("amazon_checkpoint")
        self.assertEqual((page.status, blocks.short(page.body), blocks.marker(page.body)), (200, False, "Amazon"), "the page has the menus of the site, so it is not a short page")
        self.assertIn("To continue, please click the “Continue shopping” button below.", page.document.markdown(False))
        self.assertIsNone(amazon.extract(page), "a page without #productTitle has no data")
        with self.assertRaisesRegex(errors.Blocked, r"blocked by a bot check \(Amazon\)"):
            blocks.check_body(page.status, page.body)

    def test_live_page_without_the_price_block(self):
        page = load("amazon_withheld")
        self.assertIn("To see product details, add this item to your cart.", page.document.markdown(False))
        self.assertFalse(page.document.root.xpath('//*[@id="availability"]'), "the page has no availability block")
        data = amazon.extract(page)
        self.assertEqual({name: data[name] for name in ("asin", "title", "brand", "price", "list_price", "availability", "rating", "review_count", "seller")}, {
            "asin": "B099F558S1", "title": "Anker 20W Nano Pro USB C Charger Block, Compact Fast Charger with PiQ 3.0", "brand": "Anker",
            "price": {"amount": 12.99, "currency": "USD", "display": "$12.99"}, "list_price": None, "availability": "In Stock", "rating": 4.8, "review_count": 25357,
            "seller": "AnkerDirect"}, "the price and the stock text come from the card of this product in Frequently bought together")
        self.assertEqual((len(data["bullets"]), len(data["images"]), len(data["details"])), (5, 6, 10))
        self.assertIsNone(amazon.incomplete(data))
        self.assertIsNone(blocks.marker(page.body), "a normal page has no block marker")
        # The same page without the widget, as a product that has no "Frequently bought together" gives it.
        for widget in page.document.root.xpath('//*[starts-with(@id, "sims-productBundle")]'):
            widget.drop_tree()
        data = amazon.extract(page)
        self.assertEqual((data["title"][:9], data["price"], data["availability"]), ("Anker 20W", None, None))
        self.assertEqual(amazon.incomplete(data), "the page has no price and no availability: Amazon does not send them to each route")

    def test_price_from_frequently_bought_together(self):
        base = '<span id="productTitle">Product</span><div id="priceNotAvailable_feature_div"><span>To see product details, add this item to your cart.</span></div>'
        other = ('<div data-csa-c-item-id="amzn1.asin.B0EXAMPLE2" data-csa-c-pos="2"><span class="a-price"><span class="a-offscreen">$9.99</span></span>'
                 '<span class="a-color-attainable">Only 2 left in stock</span></div>')
        this = ('<div data-csa-c-item-id="amzn1.asin.B0EXAMPLE1" data-csa-c-pos="1"><span>This item:</span><span class="a-price a-text-price"><span class="a-offscreen">$15.00</span></span>'
                '<span class="a-price"><span class="a-offscreen">$12.99</span></span><span class="a-color-attainable"> In Stock </span></div>')
        widget = f"""<div id="sims-productBundle_feature_div_0"><div data-price-totals='{{"1":"$12.99","2":"$9.99"}}'>{other}{this}</div></div>"""
        url = "https://www.amazon.com/dp/B0EXAMPLE1"
        data = amazon.extract(html_page(base + widget, url))
        self.assertEqual((data["price"], data["availability"]), ({"amount": 12.99, "currency": "USD", "display": "$12.99"}, "In Stock"), "the card with the ASIN of the page")
        self.assertIsNone(amazon.incomplete(data))
        # The price block and the availability block of the page come first.
        blocks_of_page = '<div id="corePrice_feature_div"><span class="a-price"><span class="a-offscreen">$11.49</span></span></div><div id="availability"><span>Only 5 left in stock</span></div>'
        data = amazon.extract(html_page(base + blocks_of_page + widget, url))
        self.assertEqual((data["price"]["display"], data["availability"]), ("$11.49", "Only 5 left in stock"))
        # A card of this product that is not in the widget, and a widget without a card of this product, give nothing.
        for markup in (this, f'<div id="sims-productBundle_feature_div_0">{other}</div>'):
            with self.subTest(markup[:60]):
                data = amazon.extract(html_page(base + markup, url))
                self.assertEqual((data["price"], data["availability"]), (None, None))
                self.assertIn("no price and no availability", amazon.incomplete(data))
        # One of the two fields is sufficient.
        self.assertIsNone(amazon.incomplete({"price": None, "availability": "Currently unavailable."}))
        self.assertIsNone(amazon.incomplete({"price": {"amount": 1.0, "currency": "USD", "display": "$1.00"}, "availability": None}))

    def test_other_pages_without_a_product(self):
        captcha = '<html><body><form action="/errors/validateCaptcha"><h4>Enter the characters you see below</h4><input name="field-keywords"></form><script></script></body></html>'
        self.assertEqual(blocks.marker(captcha.encode()), "Amazon")
        self.assertIsNone(amazon.extract(html_page(captcha, "https://www.amazon.com/dp/B0EXAMPLE1")))
        self.assertIsNone(amazon.extract(json_page({}, "https://www.amazon.com/dp/B0EXAMPLE1")))


# MARK: Zillow

HOME = {
    "zpid": 12345678, "homeStatus": "FOR_SALE", "price": 850000, "currency": "USD", "streetAddress": "1 Example St", "city": "Seattle", "state": "WA", "zipcode": "98101",
    "latitude": 47.6, "longitude": -122.3, "bedrooms": 3, "bathrooms": 2.5, "livingArea": 1800, "lotAreaValue": 0.12, "lotAreaUnits": "Acres", "yearBuilt": 1995,
    "homeType": "SINGLE_FAMILY", "monthlyHoaFee": 120, "zestimate": 861000, "rentZestimate": 3900, "daysOnZillow": 5, "description": "A bright home near the park.",
    "originalPhotos": [{"caption": "", "mixedSources": {"jpeg": [{"url": "https://photos.zillowstatic.com/fp/a-cc_ft_384.jpg", "width": 384}, {"url": "https://photos.zillowstatic.com/fp/a-cc_ft_1536.jpg", "width": 1536}],
                                                        "webp": [{"url": "https://photos.zillowstatic.com/fp/a-cc_ft_1536.webp", "width": 1536}]}},
                       {"mixedSources": {"jpeg": [{"url": "https://photos.zillowstatic.com/fp/b-cc_ft_960.jpg", "width": 960}]}}],
    "priceHistory": [{"date": "2026-11-28", "time": 1795824000000, "event": "Listed for sale", "price": 850000, "pricePerSquareFoot": 472, "source": "NWMLS"},
                     {"date": "2015-06-01", "event": "Sold", "price": 520000, "pricePerSquareFoot": 289, "source": "Public Record"}],
    "taxHistory": [{"time": 1735689600000, "taxPaid": 7100.5, "value": 790000, "taxIncreaseRate": 0.02}, {"time": 1704067200000, "taxPaid": 6900, "value": 760000}],
    "resoFacts": {"__typename": "ResoFacts", "hasGarage": True, "parkingCapacity": 2, "heating": ["Forced Air"], "cooling": [], "basement": None, "roofType": "", "appliances": ["Dishwasher", "Dryer"],
                  "atAGlanceFacts": [{"factLabel": "Type", "factValue": "SingleFamily"}, {"factLabel": "HOA", "factValue": None}]},
    "attributionInfo": {"agentName": "An Agent", "agentPhoneNumber": "206-555-0100", "brokerName": "A Brokerage", "brokerPhoneNumber": None, "mlsId": "2400001", "mlsName": "NWMLS"},
    "nearbyHomes": [{"zpid": 99999999, "price": 700000, "bedrooms": 2, "address": {"streetAddress": "9 Other St"}}],
}
# The older layout: the listing is in a JSON string inside the JSON, under a key that changes.
OLD_LAYOUT = {"props": {"pageProps": {"componentProps": {"zpid": 12345678, "gdpClientCache": json.dumps({
    'ForSaleShopperPlatformFullRenderQuery{"zpid":12345678}': {"property": HOME, "viewer": {"zpid": 12345678, "bedrooms": None}}})}}}}
NEW_LAYOUT = {"props": {"pageProps": {"initialData": {"other": {"zpid": "12345678", "price": 1}, "building": [{"listing": {"details": HOME}}]}}}}
JSON_LD = """<html><head><script type="application/ld+json">{"@context": "https://schema.org", "@graph": [{"@type": "BreadcrumbList"},
 {"@type": "RealEstateListing", "offers": {"@type": "Offer", "price": "850000", "priceCurrency": "USD"}, "mainEntity":
  {"@type": ["SingleFamilyResidence", "Product"], "description": "A bright home near the park.", "numberOfBedrooms": 3, "numberOfBathroomsTotal": 2.5,
   "floorSize": {"@type": "QuantitativeValue", "value": "1,800"}, "geo": {"@type": "GeoCoordinates", "latitude": 47.6, "longitude": -122.3},
   "address": {"@type": "PostalAddress", "streetAddress": "1 Example St", "addressLocality": "Seattle", "addressRegion": "WA", "postalCode": "98101"}}}]}</script></head><body></body></html>"""
PX_BLOCK = """<html lang="en"><head><title>Access to this page has been denied</title></head><body><div class="px-captcha-container"><div class="px-captcha-header">Before we continue...</div>
<div class="px-captcha-message">Press &amp; Hold to confirm you are a human (and not a bot).</div><div id="px-captcha"></div></div><script src="/px/captcha.js"></script></body></html>"""
LISTING_URL = "https://www.zillow.com/homedetails/1-Example-St-Seattle-WA-98101/12345678_zpid/"


def next_data(data):
    return f'<html><body><div id="__next"></div><script id="__NEXT_DATA__" type="application/json">{json.dumps(data)}</script></body></html>'


class Zillow(unittest.TestCase):
    def test_match(self):
        for url in [LISTING_URL, "https://www.zillow.com/homedetails/12345678_zpid/", "https://zillow.com/homedetails/1-Example-St/12345678_zpid", LISTING_URL + "?view=public"]:
            with self.subTest(url):
                self.assertTrue(zillow.match(url))
                self.assertEqual(zillow.plan(url), [url])
        for url in ["https://www.zillow.com/", "https://www.zillow.com/seattle-wa/", "https://www.zillow.com/homedetails/1-Example-St/", "https://www.zillow.com/b/12345678_zpid/",
                    "https://www.zillow.com.evil.test/homedetails/12345678_zpid/", "https://www.trulia.com/homedetails/12345678_zpid/"]:
            with self.subTest(url):
                self.assertFalse(zillow.match(url))

    def test_listing_in_a_json_string(self):
        data = zillow.extract(html_page(next_data(OLD_LAYOUT), LISTING_URL))
        self.assertEqual(data, {
            "zpid": "12345678", "url": LISTING_URL, "status": "FOR_SALE", "price": 850000, "currency": "USD",
            "address": {"street": "1 Example St", "city": "Seattle", "state": "WA", "zip": "98101"},
            "latitude": 47.6, "longitude": -122.3, "bedrooms": 3, "bathrooms": 2.5, "living_area_sqft": 1800, "lot_size": 0.12, "lot_size_unit": "Acres",
            "year_built": 1995, "home_type": "SINGLE_FAMILY", "hoa_fee": 120, "zestimate": 861000, "rent_zestimate": 3900, "days_on_zillow": 5,
            "description": "A bright home near the park.",
            "photos": ["https://photos.zillowstatic.com/fp/a-cc_ft_1536.jpg", "https://photos.zillowstatic.com/fp/b-cc_ft_960.jpg"],
            "price_history": [{"date": "2026-11-28", "event": "Listed for sale", "price": 850000, "price_per_sqft": 472, "source": "NWMLS"},
                              {"date": "2015-06-01", "event": "Sold", "price": 520000, "price_per_sqft": 289, "source": "Public Record"}],
            "tax_history": [{"year": "2025", "tax_paid": 7100.5, "value": 790000}, {"year": "2024", "tax_paid": 6900, "value": 760000}],
            "facts": {"hasGarage": True, "parkingCapacity": 2, "heating": ["Forced Air"], "appliances": ["Dishwasher", "Dryer"],
                      "atAGlanceFacts": [{"factLabel": "Type", "factValue": "SingleFamily"}, {"factLabel": "HOA"}]},
            "broker": {"agent_name": "An Agent", "agent_phone": "206-555-0100", "broker_name": "A Brokerage", "mls_id": "2400001", "mls_name": "NWMLS"},
        })
        markdown = zillow.markdown(data)
        self.assertTrue(markdown.startswith("# 1 Example St, Seattle, WA 98101\n\n- Price: $850,000\n- Status: FOR_SALE\n- Size: 3 bd · 2.5 ba · 1,800 sqft\n- Home type: SINGLE_FAMILY\n"
                                            "- Year built: 1995\n- Lot size: 0.12 Acres\n- HOA fee: $120\n- Zestimate: $861,000\n- Rent Zestimate: $3,900\n- Days on Zillow: 5\n"
                                            "- Listed by: An Agent, A Brokerage\n\n## Description\n\nA bright home near the park.\n\n## Price history\n\n| 2026-11-28 | Listed for sale | $850,000\n"), markdown)
        self.assertIn("## Tax history\n\n| 2025 | tax $7,100 | value $790,000", markdown)
        self.assertNotIn("#", zillow.text(data))

    def test_listing_is_found_on_another_path(self):
        self.assertEqual(zillow.extract(html_page(next_data(NEW_LAYOUT), LISTING_URL)), zillow.extract(html_page(next_data(OLD_LAYOUT), LISTING_URL)),
                         "the object with the most fields for this zpid is the listing")

    def test_year_built_is_read_from_the_facts_when_the_listing_has_none(self):
        # Some listings have the year only in resoFacts.
        home = {key: value for key, value in HOME.items() if key != "yearBuilt"}
        home["resoFacts"] = {**HOME["resoFacts"], "yearBuilt": 1965}
        data = zillow.extract(html_page(next_data({"props": {"pageProps": {"property": home}}}), LISTING_URL))
        self.assertEqual((data["year_built"], data["facts"]["yearBuilt"]), (1965, 1965))
        self.assertIn("- Year built: 1965\n", zillow.markdown(data))
        both = zillow.extract(html_page(next_data({"props": {"pageProps": {"property": {**home, "yearBuilt": 1995}}}}), LISTING_URL))
        self.assertEqual(both["year_built"], 1995, "the year of the listing comes first")
        neither = zillow.extract(html_page(next_data({"props": {"pageProps": {"property": {**home, "resoFacts": HOME["resoFacts"]}}}}), LISTING_URL))
        self.assertIsNone(neither["year_built"])

    def test_listing_of_another_home_is_not_used(self):
        other = "https://www.zillow.com/homedetails/9-Other-St/55555555_zpid/"
        self.assertIsNone(zillow.extract(html_page(next_data(OLD_LAYOUT), other)))
        self.assertIsNone(zillow.extract(html_page(next_data({"props": {}}), LISTING_URL)))
        self.assertIsNone(zillow.extract(html_page('<script id="__NEXT_DATA__" type="application/json">{not json</script>', LISTING_URL)))
        self.assertIsNone(zillow.extract(json_page(HOME, LISTING_URL)))

    def test_json_ld_fallback(self):
        data = zillow.extract(html_page(JSON_LD, LISTING_URL))
        self.assertEqual((data["zpid"], data["price"], data["currency"], data["bedrooms"], data["bathrooms"], data["living_area_sqft"]), ("12345678", 850000.0, "USD", 3.0, 2.5, 1800.0))
        self.assertEqual(data["address"], {"street": "1 Example St", "city": "Seattle", "state": "WA", "zip": "98101"})
        self.assertEqual((data["latitude"], data["longitude"], data["status"], data["photos"], data["facts"]), (47.6, -122.3, None, [], {}))

    def test_live_listing_page(self):
        page = load("zillow_listing")
        data = zillow.extract(page)
        self.assertEqual((data["zpid"], data["url"], data["currency"]), ("49143004", "https://www.zillow.com/homedetails/6526-17th-Ave-NE-Seattle-WA-98115/49143004_zpid/", "USD"))
        self.assertEqual(data["address"], {"street": "6526 17th Ave NE", "city": "Seattle", "state": "WA", "zip": "98115"})
        self.assertEqual((data["bedrooms"], data["bathrooms"], data["living_area_sqft"], data["year_built"], data["home_type"], data["status"]), (4, 3, 2375, 1910, "SINGLE_FAMILY", "OTHER"))
        self.assertEqual((data["lot_size"], data["lot_size_unit"], round(data["latitude"], 2), round(data["longitude"], 2)), (4181, "Square Feet", 47.68, -122.31))
        self.assertIsInstance(data["price"], int)
        self.assertGreater(data["price"], 100000)
        self.assertTrue(data["description"].startswith("This outstanding Ravenna home"))
        self.assertTrue(data["photos"] and all(photo.startswith("https://") for photo in data["photos"]))
        self.assertEqual(data["facts"]["homeType"], "SingleFamily")
        self.assertTrue(zillow.markdown(data).startswith("# 6526 17th Ave NE, Seattle, WA 98115\n\n- Price: $"))
        self.assertIsNone(blocks.marker(page.body), "a normal page has no block marker")
        self.assertIn("__NEXT_DATA__", generic.extract(page)["embedded"])

    def test_block_page(self):
        page = html_page(PX_BLOCK, LISTING_URL)
        self.assertEqual(blocks.marker(page.body), "PerimeterX")
        self.assertIsNone(zillow.extract(page))
        title_only = b"<html><head><title>Access to this page has been denied.</title></head><body><p>Reference ID</p></body></html>"
        self.assertEqual(blocks.marker(title_only), "PerimeterX")


# MARK: generic and the choice of extractor

GENERIC = """<html><head><title>Page</title>
<meta name="description" content="About the page"><meta name="Author" content="A Writer"><meta property="og:type" content="article"><meta name="twitter:site" content="@site">
<script type="application/ld+json">{"@context": "https://schema.org", "@graph": [{"@type": "WebSite", "name": "Site"}, {"@type": "Article", "headline": "Page"}]}</script>
<script type="application/ld+json">[{"@type": "Person", "name": "A
Writer"}]</script>
<script type="application/ld+json">{broken</script>
<script id="__NEXT_DATA__" type="application/json">{"props": {"pageProps": {"id": 7}}, "page": "/"}</script>
<script>window.__NUXT__ = {"state": {"count": 1}};window.__APP_CONFIG__ = (function(a){return {x: a}})(1);</script>
</head><body><p>Text</p></body></html>"""


class Generic(unittest.TestCase):
    def test_data(self):
        page = html_page(GENERIC, "https://site.test/page")
        data = generic.extract(page)
        self.assertEqual(data["json_ld"], [{"@type": "WebSite", "name": "Site"}, {"@type": "Article", "headline": "Page"}, {"@type": "Person", "name": "A\nWriter"}])
        self.assertEqual((data["open_graph"], data["twitter"]), ({"og:type": "article"}, {"twitter:site": "@site"}))
        self.assertEqual(data["meta"], {"description": "About the page", "author": "A Writer"})
        self.assertEqual(data["embedded"], {"__NEXT_DATA__": None, "__NUXT__": None, "__APP_CONFIG__": None}, "without embedded_data: only the names")
        full = generic.extract(page, embedded_data=True)["embedded"]
        self.assertEqual((full["__NEXT_DATA__"], full["__NUXT__"]), ({"props": {"pageProps": {"id": 7}}, "page": "/"}, {"state": {"count": 1}}))
        self.assertTrue(full["__APP_CONFIG__"].startswith("(function(a)"), "data that is JavaScript, not JSON, is given as text")

    def test_page_that_is_not_html(self):
        self.assertEqual(generic.extract(json_page({"a": 1}, "https://site.test/data")), {"json_ld": [], "open_graph": {}, "twitter": {}, "meta": {}, "embedded": {}, "document": {"a": 1}})
        text = fetch.Page("https://site.test/notes.txt", 200, "text/plain", "utf-8", b"Notes")
        self.assertEqual(generic.extract(text), {"json_ld": [], "open_graph": {}, "twitter": {}, "meta": {}, "embedded": {}})

    def test_choice_of_extractor(self):
        self.assertIs(extract.pick("auto", THREAD_URL), reddit)
        self.assertIs(extract.pick("auto", "https://www.amazon.de/dp/B0EXAMPLE1"), amazon)
        self.assertIs(extract.pick("auto", LISTING_URL), zillow)
        self.assertIsNone(extract.pick("auto", "https://example.com/"))
        self.assertIsNone(extract.pick("generic", THREAD_URL))
        self.assertIsNone(extract.pick("none", THREAD_URL))
        self.assertIs(extract.pick("zillow", LISTING_URL), zillow)
        with self.assertRaisesRegex(errors.InvalidRequest, "the amazon extractor does not match this URL"):
            extract.pick("amazon", THREAD_URL)


if __name__ == "__main__":
    unittest.main()
