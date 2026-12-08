"""Offline tests. Run them in the image with networking disabled: make test.

The configuration is read when `app.config` is imported, so this file sets a fixed configuration first.
"""

import os

for name in ("API_KEY", "ALLOW_UNAUTHENTICATED", "MAX_CONCURRENCY", "QUEUE_TIMEOUT", "DEFAULT_TIMEOUT", "MAX_TIMEOUT", "MAX_BYTES",
             "MAX_REDIRECTS", "MAX_COMMENT_REQUESTS", "FALLBACKS", "CHALLENGE_SECONDS", "CHALLENGE_KB", "PROXY_URLS", "PROXY_MODE", "PROXY_RETRIES", "LOG_LEVEL"):
    os.environ.pop(name, None)
for name in [name for name in os.environ if name.startswith("PROXYEMPIRE_")]:
    os.environ.pop(name)
os.environ["API_KEY"] = "test-key"
