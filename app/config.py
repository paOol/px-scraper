"""Server configuration, read from environment variables. See .env.example for each variable."""

import os
from dataclasses import dataclass, field

from . import proxyempire

PROXY_MODES = ("off", "auto", "always")
LOG_LEVELS = ("debug", "info", "warning", "error")


class ConfigError(Exception):
    """A variable has a value that the service cannot use."""


def _text(env, name, default=""):
    return (env.get(name) or "").strip() or default


def _flag(env, name, default):
    value = _text(env, name).lower()
    if not value:
        return default
    if value in ("1", "true", "yes", "on"):
        return True
    if value in ("0", "false", "no", "off"):
        return False
    raise ConfigError(f"{name} must be true or false, not {value!r}")


def _number(env, name, default, kind=int, least=None):
    value = _text(env, name)
    if not value:
        return default
    try:
        number = kind(value)
    except ValueError:
        raise ConfigError(f"{name} must be a number, not {value!r}") from None
    if least is not None and number < least:
        raise ConfigError(f"{name} must be at least {least}, not {number}")
    return number


@dataclass
class Settings:
    api_key: str = ""
    allow_unauthenticated: bool = False
    max_concurrency: int = 4
    queue_timeout: float = 10
    default_timeout: float = 30
    max_timeout: float = 90
    max_bytes: int = 10 << 20
    max_redirects: int = 5
    max_comment_requests: int = 100
    fallbacks: bool = True
    challenge_seconds: float = 10
    # RLIMIT_DATA for the solver. Deno reserves about 370 MB at start, so this leaves the scripts about 400 MB.
    challenge_kb: int = 768 << 10
    challenge_bin: str = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bin", "challenge")
    proxy_urls: list = field(default_factory=list)
    proxyempire: object = None  # a proxyempire.Account, or None without a ProxyEmpire login
    proxy_mode: str = "off"
    proxy_retries: int = 2
    log_level: str = "info"

    @classmethod
    def from_env(cls, env=None):
        env = os.environ if env is None else env
        proxy_urls = [entry.strip() for entry in _text(env, "PROXY_URLS").split(",") if entry.strip()]
        try:
            account = proxyempire.from_env(env)
        except ValueError as error:
            raise ConfigError(str(error)) from None
        proxy_mode = _text(env, "PROXY_MODE", "auto" if proxy_urls or account else "off").lower()
        if proxy_mode not in PROXY_MODES:
            raise ConfigError(f"PROXY_MODE must be one of {', '.join(PROXY_MODES)}, not {proxy_mode!r}")
        if proxy_mode == "always" and not proxy_urls and not account:
            raise ConfigError("PROXY_MODE=always needs a proxy: set PROXYEMPIRE_USERNAME and PROXYEMPIRE_PASSWORD, or PROXY_URLS")
        log_level = _text(env, "LOG_LEVEL", "info").lower()
        if log_level not in LOG_LEVELS:
            raise ConfigError(f"LOG_LEVEL must be one of {', '.join(LOG_LEVELS)}, not {log_level!r}")
        settings = cls(
            api_key=_text(env, "API_KEY"),
            allow_unauthenticated=_flag(env, "ALLOW_UNAUTHENTICATED", False),
            max_concurrency=_number(env, "MAX_CONCURRENCY", 4, least=1),
            queue_timeout=_number(env, "QUEUE_TIMEOUT", 10, float, least=0),
            default_timeout=_number(env, "DEFAULT_TIMEOUT", 30, float, least=1),
            max_timeout=_number(env, "MAX_TIMEOUT", 90, float, least=1),
            max_bytes=_number(env, "MAX_BYTES", 10 << 20, least=1024),
            max_redirects=_number(env, "MAX_REDIRECTS", 5, least=0),
            max_comment_requests=_number(env, "MAX_COMMENT_REQUESTS", 100, least=0),
            fallbacks=_flag(env, "FALLBACKS", True),
            challenge_seconds=_number(env, "CHALLENGE_SECONDS", 10, float, least=1),
            challenge_kb=_number(env, "CHALLENGE_KB", 768 << 10, least=1),
            proxy_urls=proxy_urls,
            proxyempire=account,
            proxy_mode=proxy_mode,
            proxy_retries=_number(env, "PROXY_RETRIES", 2, least=1),
            log_level=log_level,
        )
        if _text(env, "CHALLENGE_BIN"):
            settings.challenge_bin = _text(env, "CHALLENGE_BIN")
        if settings.default_timeout > settings.max_timeout:
            raise ConfigError("DEFAULT_TIMEOUT must not be more than MAX_TIMEOUT")
        return settings

    def check_auth(self):
        """The service must not start open to all callers by accident."""
        if not self.api_key and not self.allow_unauthenticated:
            raise ConfigError("API_KEY is not set. Set API_KEY, or set ALLOW_UNAUTHENTICATED=true for local use only.")


# Tests change attributes of this object. Code reads it at call time, not at import time.
settings = Settings.from_env()
