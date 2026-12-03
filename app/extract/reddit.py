"""Reddit thread: the post and its comment tree.

The data comes from Reddit's JSON endpoint. If that is blocked, it comes from the old.reddit page,
which is plain server-side HTML, and then from the normal www page.

The www page has only the first comments. expand() loads more of them, with the requests that the
page itself sends when a reader opens "more replies".
"""

import json
import re
import time
from collections import deque
from datetime import datetime, timezone
from urllib.parse import urlsplit

from ..errors import ScrapeError
from ..render import join
from .dom import clean, first, has, markdown_of, number, plain
from .dom import text as find_text

NAME = "reddit_thread"
SITE = "https://www.reddit.com"
HOSTS = {"reddit.com", "www.reddit.com", "old.reddit.com", "new.reddit.com", "np.reddit.com", "m.reddit.com"}
SHORT_HOST = "redd.it"
THREAD = re.compile(r"^/(?:(?:r|u|user)/[^/]+/)?comments/([a-z0-9]+)(?:/|$)", re.IGNORECASE)
SHARE = re.compile(r"^/(?:r|u|user)/[^/]+/s/[A-Za-z0-9]+/?$")
SHORT = re.compile(r"^/([a-z0-9]+)/?$", re.IGNORECASE)
# The www page loads the comments that it leaves out from this path: a POST with the `cursor` of a "more replies" element.
MORE = "/svc/shreddit/more-comments/"
# The page of one comment. A "more replies" link leads there when the replies are too deep for MORE.
BRANCH = re.compile(r"^/(?:r|u|user)/[^/]+/comments/([a-z0-9]+)/comment/[a-z0-9]+/?$", re.IGNORECASE)
# The headers that the www page sends with a POST to MORE.
PARTIAL = {"content-type": "application/x-www-form-urlencoded", "accept": "text/vnd.reddit.partial+html, text/html;q=0.9"}
# Seconds between two requests for more comments.
PAUSE = 0.25
NO_EFFECT = "max_comment_requests had no effect: only the www page of Reddit can load more comments, and this thread came from another source"


def thread_id(url):
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if host == SHORT_HOST:
        found = SHORT.match(parts.path)
    elif host in HOSTS:
        found = THREAD.match(parts.path)
    else:
        found = None
    return found.group(1).lower() if found else None


def indirect(url):
    """True for a share link. Its redirect gives the thread URL."""
    parts = urlsplit(url)
    return (parts.hostname or "").lower() in HOSTS and bool(SHARE.match(parts.path))


def direct(url):
    return thread_id(url) is not None


def match(url):
    return direct(url) or indirect(url)


def plan(url):
    found = thread_id(url)
    if not found:
        return [url]
    return [
        # raw_json=1 stops HTML entity escapes in the text.
        f"{SITE}/comments/{found}.json?raw_json=1&limit=500",
        f"https://old.reddit.com/comments/{found}/?limit=500",
        f"{SITE}/comments/{found}/",
    ]


def extract(page):
    if page.document is None:
        try:
            return from_json(json.loads(page.decoded()))
        except ValueError:
            return None
    root = page.document.root
    if root.xpath(f'//div[{has("thing")} and {has("link")}]'):
        return from_old(root, page.url)
    if root.xpath("//shreddit-post"):
        return from_new(page.document, page.url)
    return None


def absolute(path):
    if not path:
        return None
    return path if path.startswith(("http://", "https://")) else SITE + path


# MARK: JSON endpoint


def from_json(listing):
    """The answer is a list of two listings: the post, then the comments."""
    try:
        post = listing[0]["data"]["children"][0]["data"]
        children = listing[1]["data"]["children"]
    except (KeyError, IndexError, TypeError):
        return None
    if not isinstance(post, dict) or not post.get("id"):
        return None
    more = [0]
    comments = [found for found in (json_comment(child, 0, more) for child in children) if found]
    return {
        "id": post.get("id"),
        "subreddit": post.get("subreddit"),
        "title": post.get("title"),
        "author": post.get("author"),
        "created_utc": number(post.get("created_utc"), int),
        "score": number(post.get("score"), int),
        "upvote_ratio": number(post.get("upvote_ratio")),
        "num_comments": number(post.get("num_comments"), int),
        "flair": post.get("link_flair_text") or None,
        "over_18": bool(post.get("over_18")),
        "url": post.get("url"),
        "permalink": absolute(post.get("permalink")),
        "selftext": post.get("selftext") or "",
        "is_self": bool(post.get("is_self")),
        "comments": comments,
        "more_comments": more[0],
    }


def json_comment(child, depth, more):
    if not isinstance(child, dict) or not isinstance(child.get("data"), dict):
        return None
    data = child["data"]
    if child.get("kind") == "more":
        # Comments that Reddit left out. /api/morechildren is not called.
        more[0] += number(data.get("count"), int) or 0
        return None
    if child.get("kind") != "t1":
        return None
    # `replies` is an empty string when there are none.
    replies = data.get("replies")
    children = replies.get("data", {}).get("children", []) if isinstance(replies, dict) else []
    return {
        "id": data.get("id"),
        "author": data.get("author"),
        "body": data.get("body") or "",
        "score": number(data.get("score"), int),
        "created_utc": number(data.get("created_utc"), int),
        "depth": depth,
        "replies": [found for found in (json_comment(reply, depth + 1, more) for reply in children) if found],
    }


# MARK: old.reddit page


def timestamp(value):
    """Seconds since 1970 from an ISO time, or None."""
    try:
        return int(datetime.fromisoformat((value or "").replace("Z", "+00:00")).timestamp())
    except ValueError:
        return None


def from_old(root, base):
    post = first(root, f'//div[{has("thing")} and {has("link")}]')
    more = [0]
    comments = [old_comment(thing, 0, more, base)
                for thing in root.xpath(f'//div[{has("commentarea")}]/div[{has("sitetable")}]/div[{has("thing")}]')]
    body = first(post, f'.//div[{has("expando")}]//div[{has("usertext-body")}]/div[{has("md")}]')
    ratio = re.search(r"(\d+)%", find_text(root, f'//div[{has("linkinfo")}]//div[{has("score")}]') or "")
    created = number(post.get("data-timestamp"), int)
    return {
        "id": (post.get("data-fullname") or "").removeprefix("t3_") or None,
        "subreddit": post.get("data-subreddit"),
        "title": find_text(post, f'.//a[{has("title")}]'),
        "author": post.get("data-author"),
        "created_utc": created // 1000 if created else None,
        "score": number(post.get("data-score"), int),
        "upvote_ratio": int(ratio.group(1)) / 100 if ratio else None,
        "num_comments": number(post.get("data-comments-count"), int),
        "flair": find_text(post, f'.//span[{has("linkflairlabel")}]'),
        "over_18": post.get("data-nsfw") == "true",
        "url": absolute(post.get("data-url")),
        "permalink": absolute(post.get("data-permalink")),
        "selftext": markdown_of(body, base) if body is not None else "",
        "is_self": (post.get("data-domain") or "").startswith("self."),
        "comments": [found for found in comments if found],
        "more_comments": more[0],
    }


def old_comment(thing, depth, more, base):
    classes = (thing.get("class") or "").split()
    if "morechildren" in classes or "morerecursion" in classes:
        more[0] += number(re.sub(r"^\D*", "", find_text(thing, ".//a") or ""), int) or 0
        return None
    if "comment" not in classes:
        return None
    entry = first(thing, f'./div[{has("entry")}]')
    if entry is None:
        return None
    body = first(entry, f'.//div[{has("usertext-body")}]/div[{has("md")}]')
    score = first(entry, f'.//span[{has("score")} and {has("unvoted")}]')
    made = first(entry, ".//time[@datetime]")
    replies = [old_comment(child, depth + 1, more, base)
               for child in thing.xpath(f'./div[{has("child")}]/div[{has("sitetable")}]/div[{has("thing")}]')]
    return {
        "id": (thing.get("data-fullname") or "").removeprefix("t1_") or None,
        "author": thing.get("data-author"),
        "body": markdown_of(body, base) if body is not None else "",
        "score": number(score.get("title"), int) if score is not None else None,
        "created_utc": timestamp(made.get("datetime")) if made is not None else None,
        "depth": depth,
        "replies": [found for found in replies if found],
    }


# MARK: www page


def from_new(document, base):
    """The www page shows the post as <shreddit-post> and each comment as <shreddit-comment>, with attributes.

    The page has only the first comments. Reddit sends them after </html>, so they are not in the first root element.
    """
    post = first(document.root, "//shreddit-post")
    body = first(post, './/*[@slot="text-body"]')
    kind = (post.get("post-type") or "").lower()
    top, open_at, shown_count = [], {}, 0
    for node in document.elements("shreddit-comment"):
        depth = number(node.get("depth"), int) or 0
        comment = www_comment(node, base, depth)
        shown_count += 1
        open_at[depth] = comment
        (open_at[depth - 1]["replies"] if depth and depth - 1 in open_at else top).append(comment)
    total = number(post.get("comment-count"), int)
    ratio = number(post.get("upvote-ratio"))
    return {
        "id": (post.get("id") or "").removeprefix("t3_") or None,
        "subreddit": post.get("subreddit-name") or (post.get("subreddit-prefixed-name") or "").removeprefix("r/") or None,
        "title": clean(post.get("post-title")) or None,
        "author": post.get("author"),
        "created_utc": timestamp(post.get("created-timestamp")),
        "score": number(post.get("score"), int),
        "upvote_ratio": round(ratio, 2) if ratio is not None else None,
        "num_comments": total,
        "flair": find_text(post, './/*[@slot="post-flair"]'),
        "over_18": post.get("nsfw") is not None,
        "url": absolute(post.get("content-href")),
        "permalink": absolute(post.get("permalink")),
        "selftext": markdown_of(body, base) if body is not None else "",
        "is_self": (post.get("domain") or "").startswith("self.") or kind in ("text", "self"),
        "comments": top,
        "more_comments": max(0, total - shown_count) if total is not None else 0,
    }


def comment_id(node):
    return (node.get("thingid") or "").removeprefix("t1_") or None


def www_comment(node, base, depth):
    # The body of a reply is also inside the element of its parent.
    own = [found for found in node.xpath('.//div[@slot="comment"]') if next(found.iterancestors("shreddit-comment"), None) is node]
    made = first(node, ".//time[@datetime]")
    return {
        "id": comment_id(node),
        "author": node.get("author"),
        "body": markdown_of(own[0], base) if own else "",
        "score": number(node.get("score"), int),
        "created_utc": timestamp(node.get("created") or (made.get("datetime") if made is not None else "")),
        "depth": depth,
        "replies": [],
    }


# MARK: more comments of the www page


def requests_in(document, base, thread):
    """The requests for the comments that a page leaves out, in page order: (method, URL, cursor).

    The addresses come from the page, so only two kinds are accepted, and only on the site of `base`.
    """
    site, found = urlsplit(base)[:2], []
    for node in document.elements("faceplate-partial", "a"):
        if node.tag == "a":
            # A link in the place of the replies: they are too deep for MORE, and only the page of the comment has them.
            if node.get("slot") != "children" or next(node.iterancestors("faceplate-partial"), None) is not None:
                continue
            address, cursor = join(base, (node.get("href") or "").strip()), None
            branch = BRANCH.match(urlsplit(address).path)
            wanted = branch is not None and branch.group(1).lower() == (thread or "").lower()
        else:
            address = join(base, (node.get("src") or "").strip())
            cursor = next(iter(node.xpath('.//input[@name="cursor"]/@value')), None)
            wanted = cursor is not None and urlsplit(address).path.startswith(MORE)
        if wanted and urlsplit(address)[:2] == site:
            found.append(("GET" if cursor is None else "POST", address, cursor))
    return found


def add_comments(document, base, known, top):
    """Put the comments of an answer into the tree, each one below its parent."""
    for node in document.elements("shreddit-comment"):
        found = comment_id(node)
        if not found or found in known:
            continue
        parent = (node.get("parentid") or "").removeprefix("t1_") or None
        above = known.get(parent)
        if parent and above is None:
            # A reply to a comment that the tree does not have: it has no place.
            continue
        # The page of one comment counts the depth from that comment, so the depth comes from the parent.
        comment = www_comment(node, base, above["depth"] + 1 if above else 0)
        known[found] = comment
        (above["replies"] if above else top).append(comment)


def size(comments):
    return sum(1 + size(comment["replies"]) for comment in comments)


def expand(page, data, client, limit):
    """Load comments that the www page leaves out, with at most `limit` requests. Returns a warning, or None.

    `data` changes in place. Each "more replies" element of the page gives one request, in page order.
    An answer can have more of these elements: they go to the end of the line. The requests stop at
    the first one that fails, because the next ones would get the same refusal.
    """
    if page.document is None or not page.document.root.xpath("//shreddit-post"):
        return NO_EFFECT if data.get("more_comments") else None
    known, top = {}, data["comments"]
    line = deque(top)
    while line:
        comment = line.popleft()
        if comment["id"]:
            known[comment["id"]] = comment
        line.extend(comment["replies"])
    # A page can have the same request more than one time.
    waiting = deque(dict.fromkeys(requests_in(page.document, page.url, data.get("id"))))
    seen = set(waiting)
    token = client.cookie("csrf_token") or ""
    sent, problem = 0, None
    while waiting and sent < limit:
        method, address, cursor = waiting.popleft()
        if sent:
            time.sleep(PAUSE)
        sent += 1
        try:
            if method == "POST":
                answer = client.load(method, address, {"cursor": cursor, "csrf_token": token}, PARTIAL)
            else:
                answer = client.load(method, address)
        except ScrapeError as error:
            problem = error.message
            break
        if answer.document is None:
            continue
        add_comments(answer.document, page.url, known, top)
        # The addresses are joined to the URL of the thread page, not to the URL of the answer, which a redirect can change.
        for request in requests_in(answer.document, page.url, data.get("id")):
            if request not in seen:
                seen.add(request)
                waiting.append(request)
    total = data.get("num_comments")
    data["more_comments"] = max(0, total - size(top)) if total is not None else 0
    return f"comment request {sent} failed, and no more were sent: {problem}" if problem else None


# MARK: output


def canonical(data):
    return data.get("permalink")


def metadata(data):
    made = data.get("created_utc")
    return {
        "title": data.get("title"),
        "canonical": data.get("permalink"),
        "site_name": "Reddit",
        "published_time": datetime.fromtimestamp(made, timezone.utc).isoformat().replace("+00:00", "Z") if made else None,
    }


def shown(value, fallback="?"):
    return fallback if value is None else str(value)


def write(data, bare):
    made = data.get("created_utc")
    facts = [f"r/{shown(data.get('subreddit'))}", f"u/{shown(data.get('author'), '[deleted]')}", f"{shown(data.get('score'))} points",
             f"{shown(data.get('num_comments'))} comments"]
    if made:
        facts.append(datetime.fromtimestamp(made, timezone.utc).strftime("%Y-%m-%d"))
    lines = [("" if bare else "# ") + shown(data.get("title"), ""), "", " · ".join(facts), ""]
    if not data.get("is_self") and data.get("url"):
        lines += [data["url"], ""]
    if data.get("selftext"):
        lines += [data["selftext"].strip(), ""]
    lines += ["Comments" if bare else "## Comments", ""]

    def add(comment):
        indent = "  " * (comment.get("depth") or 0)
        author, score = shown(comment.get("author"), "[deleted]"), shown(comment.get("score"))
        head = f"{author} ({score}): " if bare else f"- **{author}** ({score}): "
        body = (comment.get("body") or "").strip().split("\n")
        lines.append(indent + head + body[0])
        # The next lines of a body stay inside its list item.
        lines.extend((indent + "  " + line).rstrip() for line in body[1:])
        for reply in comment.get("replies") or []:
            add(reply)

    for comment in data.get("comments") or []:
        add(comment)
    if data.get("more_comments"):
        lines += ["", f"{data['more_comments']} more comments are not shown."]
    return plain(lines)


def markdown(data):
    return write(data, False)


def text(data):
    return write(data, True)
