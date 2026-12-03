"""A local stand-in website and a CONNECT proxy, for the offline tests.

`Site` is ported from sharp-search tests/test.py (MIT), with more paths.
"""

import base64
import http.server
import json
import select
import socket
import socketserver
import threading
import time
from urllib.parse import parse_qs, urlsplit

BOT_CHECK = (b'<form method="GET" action="/checked"><input type="hidden" name="solution"></form><script>document.cookie = "passed=1";'
             b'document.addEventListener("DOMContentLoaded", async () => { const form = document.forms[0];'
             b'form.elements.namedItem("solution").value = await (async (e) => e + e)("ab"); form.requestSubmit() })</script>')
ARTICLE = b"<title>Article</title><main><h1>Article</h1><p>" + b"A long text. " * 200 + b"</p></main><script></script>"


class Site(http.server.BaseHTTPRequestHandler):
    """Local stand-in for a public website."""

    def do_GET(self):
        path, query = urlsplit(self.path).path, parse_qs(urlsplit(self.path).query)
        port = self.server.server_port
        agent = self.headers.get("user-agent") or ""
        self.server.seen.append((path, agent))
        if path == "/hop":
            self.answer(302, location="/page")
        elif path == "/loop":
            self.answer(302, location="/loop")
        elif path == "/away":
            self.answer(302, location=f"http://127.0.0.2:{port}/page")
        elif path == "/page":
            self.answer(200, b"<title>Arrived</title><p>Arrived</p>")
        elif path == "/checked":
            passed = query.get("solution") == ["abab"] and "passed=1" in (self.headers.get("cookie") or "")
            self.answer(200, b"<p>Welcome</p>" if passed else BOT_CHECK)
        elif path == "/shell":
            self.answer(200, b"<p>Welcome to the page</p>" if agent.startswith("Slackbot") else b"<nav>" + b'<a href="/page">Page</a>' * 10 + b"</nav><p>Loading...</p><script></script>")
        elif path == "/splash":
            self.answer(200, b"<p>Welcome to the page</p>" if agent.startswith("Slackbot") else b"<p>Checking</p><script></script>")
        elif path == "/anubis":
            self.answer(200, b'<script id="anubis_version">"v1"</script><p>Making sure you\'re not a bot!</p>' if "Mozilla" in agent else b"<p>Welcome</p>")
        elif path == "/previews":
            self.answer(200 if agent.startswith("Slackbot") else 403, b"<p>Welcome</p>")
        elif path == "/refused":
            self.answer(403 if "Safari" in agent else 200)
        elif path == "/picture":
            self.answer(200, b"\x89PNG", kind="image/png")
        elif path == "/search":
            self.answer(302, location="/page")
        elif path == "/drip":
            self.send_response(200)
            self.send_header("content-type", "text/html")
            self.end_headers()
            try:
                for _ in range(200):
                    self.wfile.write(b"<p>Drop</p>")
                    self.wfile.flush()
                    time.sleep(0.1)
            except OSError:
                pass
        # The paths below are not in sharp-search.
        elif path == "/article":
            self.answer(200, ARTICLE)
        elif path == "/big":
            self.answer(200, b"<p>" + b"word " * 2000 + b"</p>")
        elif path == "/data":
            self.answer(200, b'{"name": "value"}', kind="application/json")
        elif path == "/unavailable":
            self.answer(503, b"<p>Sorry! Something went wrong!</p>")
        elif path == "/captcha":
            self.answer(200, b'<title>Access to this page has been denied</title><div id="px-captcha"></div><p>Press &amp; Hold</p><script></script>')
        elif path == "/quoted":
            self.answer(200, b"<main><p>The block page says: You've been blocked by network security. " + b"More text. " * 200 + b"</p></main>")
        elif path == "/headers":
            sent = {name: self.headers.get(name) for name in ("accept-language", "cookie", "referer", "user-agent")}
            self.answer(200, b"<p>" + json.dumps(sent).encode() + b"</p>")
        elif path == "/cookie-hop":
            self.answer(302, location=f"http://localhost:{port}/headers")
        elif path == "/share":
            self.answer(302, location="/thread/abc")
        elif path == "/thread/abc":
            self.answer(200, b"<title>Thread</title><p>The thread</p>")
        elif path == "/via-proxy":
            self.answer(403 if self.server.blocks else 200, b"<p>Through the proxy</p>")
        elif path == "/token":
            self.answer(200, b"<title>Thread</title><p>The thread</p>", cookie="csrf_token=abc123; Path=/")
        else:
            self.answer(404, b"<p>Not here</p>")

    def do_POST(self):
        path = urlsplit(self.path)
        form = parse_qs(self.rfile.read(int(self.headers.get("content-length") or 0)).decode())
        self.server.seen.append((path.path, self.headers.get("user-agent") or ""))
        if path.path == "/more":
            # An HTML fragment that shows what the request had.
            sent = {"query": path.query, "form": form, **{name: self.headers.get(name) for name in ("cookie", "accept", "content-type")}}
            self.answer(200, b"<div><p>" + json.dumps(sent).encode() + b"</p></div>", kind="text/vnd.site.partial+html")
        else:
            self.answer(404, b"<p>Not here</p>")

    def answer(self, status, body=b"", kind="text/html", location=None, cookie=None):
        self.send_response(status)
        self.send_header("content-type", kind)
        if location:
            self.send_header("location", location)
        if cookie:
            self.send_header("set-cookie", cookie)
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class SiteServer(http.server.ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, blocks=False):
        super().__init__(("127.0.0.1", 0), Site)
        self.seen = []  # (path, user agent) of each request
        self.blocks = blocks  # /via-proxy answers 403
        self.base = f"http://127.0.0.1:{self.server_port}"
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def stop(self):
        self.shutdown()
        self.server_close()


class Tunnel(socketserver.StreamRequestHandler):
    """One CONNECT request. The proxy records it, and then moves bytes between the client and the site."""

    def handle(self):
        line = self.rfile.readline().decode("latin-1").strip()
        headers = {}
        while header := self.rfile.readline().decode("latin-1").strip():
            name, _, value = header.partition(":")
            headers[name.strip().lower()] = value.strip()
        given = headers.get("proxy-authorization", "")
        user = base64.b64decode(given.split(" ", 1)[1]).decode() if given.lower().startswith("basic ") else ""
        self.server.seen.append((line, user))
        if not line.startswith("CONNECT ") or self.server.refuse(user):
            self.wfile.write(b'HTTP/1.1 407 Proxy Authentication Required\r\nProxy-Authenticate: Basic realm="proxy"\r\nContent-Length: 0\r\n\r\n')
            return
        # Every host leads to a local site, so that a test can use a host name that does not resolve.
        port = self.server.upstream or int(line.split(" ")[1].rsplit(":", 1)[1])
        try:
            upstream = socket.create_connection(("127.0.0.1", port), timeout=5)
        except OSError:
            self.wfile.write(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
            return
        with upstream:
            self.wfile.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
            self.wfile.flush()
            other = {self.connection: upstream, upstream: self.connection}
            while True:
                ready = select.select(list(other), [], [], 30)[0]
                if not ready:
                    return
                for source in ready:
                    data = source.recv(65536)
                    if not data:
                        return
                    other[source].sendall(data)


class ConnectProxy(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Tunnel)
        self.seen = []  # (request line, user:password) of each request
        self.refuse = lambda user: False  # True makes the proxy answer 407
        self.upstream = None  # a port that receives every tunnel, in place of the port in the request
        self.port = self.server_address[1]
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def users(self):
        return [user for _, user in self.seen]

    def stop(self):
        self.shutdown()
        self.server_close()
