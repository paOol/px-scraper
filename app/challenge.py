"""Runs bin/challenge, the solver for JavaScript bot checks. Ported from sharp-search src/fetch.py (MIT).

The scripts of a bot check are untrusted. They run only in the solver: a Deno binary with no file,
network, or process access. The Deno permissions are the sandbox. Never run them in this process.
"""

import json
import subprocess
from urllib.parse import urlsplit

from .config import settings

ROUNDS = 2  # solver rounds on one route


def run_scripts(address, html):
    """Return the navigation that the page's scripts trigger, {} if none, or None if the run fails."""
    # The shell sets the memory limit and then becomes the solver, so that the timeout stops the solver
    # itself. preexec_fn is not safe in a program with threads.
    command = ["/bin/sh", "-c", f'ulimit -d {int(settings.challenge_kb)} && exec "$0"', settings.challenge_bin]
    try:
        answer = subprocess.run(command, input=json.dumps({"url": address, "html": html}).encode(), capture_output=True,
                                timeout=settings.challenge_seconds, check=True)
        step = json.loads(answer.stdout)
    except Exception:
        return None
    return step if isinstance(step, dict) else None


def origin(address):
    parts = urlsplit(address)
    try:
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError:
        port = None
    return parts.scheme, parts.hostname, port


def navigation(session, address, html):
    """The request that the bot check wants next, as (method, url, body, headers), or None."""
    step = run_scripts(address, html)
    if not step or not isinstance(step.get("url"), str) or not isinstance(step.get("method"), str):
        return None
    site = origin(address)
    # A bot check sends the browser back to its own site. A navigation to another origin is not followed.
    if site[0] not in ("http", "https") or None in site or origin(step["url"]) != site:
        return None
    if step["method"].upper() not in ("GET", "POST"):
        return None
    cookie = step.get("cookie")
    for pair in (cookie if isinstance(cookie, str) else "").split(";"):
        name, _, value = pair.strip().partition("=")
        if name:
            session.cookies.set(name, value, domain=site[1])
    body = step.get("body") if isinstance(step.get("body"), str) else None
    kind = step.get("type") if isinstance(step.get("type"), str) else None
    return step["method"].upper(), step["url"], body, {"content-type": kind} if kind else None
