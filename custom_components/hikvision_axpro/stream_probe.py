"""Isolated bounded HTTP observation client for AX Pro alertStream.

Reuses an already authenticated hikaxpro client's host, cookie, and user level
for a single read-only GET to /ISAPI/Event/notification/alertStream.
No logging, no disk writes, no redirects, no proxies, no retries, no cookie
storage, no decompression, no re-authentication, and no raw input retention.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping, MutableMapping
import ipaddress
import re
from typing import Any, Final

import aiohttp
import yarl

from .stream_parser import (
    CIDDetails,
    COUNT_KEYS,
    MAX_PARTS,
    MultipartStreamParser,
    parse_multipart_content_type,
)

__all__ = (
    "ALERT_STREAM_PATH",
    "CIDDetails",
    "CONNECT_TIMEOUT_SECONDS",
    "COUNT_KEYS",
    "EXTENDED_DURATION_SECONDS",
    "EXTENDED_MAX_PARTS",
    "IDLE_READ_TIMEOUT_SECONDS",
    "MAX_BYTES",
    "MAX_DURATION_SECONDS",
    "MAX_PARTS",
    "OUTCOMES",
    "observe_stream",
)

ALERT_STREAM_PATH: Final[str] = "/ISAPI/Event/notification/alertStream"

MAX_DURATION_SECONDS: float = 120.0
EXTENDED_DURATION_SECONDS: int = 15 * 60
EXTENDED_MAX_PARTS: int = 1024
MAX_BYTES: int = 8 * 1024 * 1024
CONNECT_TIMEOUT_SECONDS: float = 10.0
IDLE_READ_TIMEOUT_SECONDS: float = 30.0
READ_CHUNK_SIZE: Final[int] = 16 * 1024

OUTCOME_COMPLETE: Final[str] = "complete"
OUTCOME_TIME_LIMIT: Final[str] = "time_limit"
OUTCOME_SIZE_LIMIT: Final[str] = "size_limit"
OUTCOME_PART_LIMIT: Final[str] = "part_limit"
OUTCOME_TIMEOUT: Final[str] = "timeout"
OUTCOME_AUTH_REQUIRED: Final[str] = "auth_required"
OUTCOME_HTTP_ERROR: Final[str] = "http_error"
OUTCOME_UNSUPPORTED: Final[str] = "unsupported"
OUTCOME_INVALID: Final[str] = "invalid"
OUTCOME_CONNECTION_ERROR: Final[str] = "connection_error"

OUTCOMES: Final[tuple[str, ...]] = (
    OUTCOME_COMPLETE,
    OUTCOME_TIME_LIMIT,
    OUTCOME_SIZE_LIMIT,
    OUTCOME_PART_LIMIT,
    OUTCOME_TIMEOUT,
    OUTCOME_AUTH_REQUIRED,
    OUTCOME_HTTP_ERROR,
    OUTCOME_UNSUPPORTED,
    OUTCOME_INVALID,
    OUTCOME_CONNECTION_ERROR,
)

_FORBIDDEN_HOST_CHARS: Final[frozenset[str]] = frozenset("/\\?#@%")
_HOST_LABEL_RE: Final[re.Pattern[str]] = re.compile(
    r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
)
_PORT_RE: Final[re.Pattern[str]] = re.compile(r"[1-9][0-9]{0,4}")


def _parse_port(port_str: str) -> int | None:
    if _PORT_RE.fullmatch(port_str) is None:
        return None
    port = int(port_str)
    if 1 <= port <= 65535:
        return port
    return None


def _is_valid_hostname(host: str) -> bool:
    if not host or len(host) > 253:
        return False
    labels = host.split(".")
    if any(not label or _HOST_LABEL_RE.fullmatch(label) is None for label in labels):
        return False
    # Reject shorthand numeric IPs like 127.1, 192.168.1, 2130706433, 999.999.999.999.
    if labels[-1].isdigit():
        return False
    return True


def _build_stream_url(raw_host: Any) -> yarl.URL | None:
    """Strictly validate a host[:port] authority and build the alertStream URL."""
    if not isinstance(raw_host, str) or not raw_host or not raw_host.isascii():
        return None
    if any(ord(ch) <= 0x20 or ord(ch) >= 0x7F or ch in _FORBIDDEN_HOST_CHARS for ch in raw_host):
        return None

    host_part: str
    port: int | None = None

    if raw_host.startswith("["):
        close_idx = raw_host.find("]")
        if close_idx <= 1:
            return None
        ipv6_text = raw_host[1:close_idx]
        remainder = raw_host[close_idx + 1 :]
        if remainder:
            if not remainder.startswith(":"):
                return None
            port = _parse_port(remainder[1:])
            if port is None:
                return None
        try:
            ipaddress.IPv6Address(ipv6_text)
        except ValueError:
            return None
        host_part = ipv6_text
    else:
        if "[" in raw_host or "]" in raw_host:
            return None
        colon_count = raw_host.count(":")
        if colon_count > 1:
            return None
        if colon_count == 1:
            host_part, port_str = raw_host.split(":", 1)
            port = _parse_port(port_str)
            if port is None:
                return None
        else:
            host_part = raw_host

        try:
            ipaddress.IPv4Address(host_part)
        except ValueError:
            if not _is_valid_hostname(host_part):
                return None

    try:
        url = yarl.URL.build(
            scheme="http",
            host=host_part,
            port=port,
            path=ALERT_STREAM_PATH,
        )
    except ValueError:
        return None

    if (
        url.scheme != "http"
        or url.host is None
        or url.user is not None
        or url.password is not None
        or url.raw_path != ALERT_STREAM_PATH
        or url.raw_query_string != ""
        or url.raw_fragment != ""
    ):
        return None
    return url


def _header_values(headers: Mapping[str, str], name: str) -> list[str]:
    """Read all values for a header name case-insensitively."""
    getall = getattr(headers, "getall", None)
    if callable(getall):
        try:
            return [str(value) for value in getall(name)]
        except KeyError:
            return []
    target = name.lower()
    return [
        str(value)
        for key, value in headers.items()
        if isinstance(key, str) and key.lower() == target
    ]


def _has_unsupported_content_encoding(headers: Mapping[str, str]) -> bool:
    for raw_value in _header_values(headers, "Content-Encoding"):
        for token in raw_value.split(","):
            normalized = token.strip().lower()
            if normalized and normalized != "identity":
                return True
    return False


def _validate_client_request(
    client: Any,
    counts: Any,
) -> tuple[yarl.URL, dict[str, str]] | str:
    """Validate client credentials/host and return (url, headers) or an outcome."""
    if client is None or not isinstance(counts, MutableMapping):
        return OUTCOME_INVALID

    url = _build_stream_url(getattr(client, "host", None))
    if url is None:
        return OUTCOME_INVALID

    user_level = getattr(client, "user_level", None)
    if user_level is not None and (type(user_level) is not int or user_level < 0):
        return OUTCOME_INVALID

    cookie = getattr(client, "_cookie", None)
    if cookie is None:
        return OUTCOME_AUTH_REQUIRED
    if not isinstance(cookie, str):
        return OUTCOME_INVALID
    if not cookie.strip():
        return OUTCOME_AUTH_REQUIRED
    if not cookie.isascii() or any(ord(ch) < 0x20 or ord(ch) >= 0x7F for ch in cookie):
        return OUTCOME_INVALID

    headers: dict[str, str] = {
        "Cookie": cookie.strip(),
        "Accept-Encoding": "identity",
        "Connection": "close",
    }
    if user_level is not None:
        headers["X-Userlevel"] = str(user_level)

    return url, headers


async def observe_stream(
    client: Any,
    counts: dict[str, int],
    *,
    extended: bool = False,
    on_message: Callable[[str, frozenset[str]], None] | None = None,
    on_live: Callable[[str, bytes, CIDDetails], None] | None = None,
    on_open: Callable[[], None] | None = None,
) -> str:
    """Perform one bounded, isolated alertStream observation and update counts."""
    validated = _validate_client_request(client, counts)
    if isinstance(validated, str):
        return validated
    url, headers = validated

    max_duration = EXTENDED_DURATION_SECONDS if extended else MAX_DURATION_SECONDS
    max_bytes = MAX_BYTES
    max_parts = EXTENDED_MAX_PARTS if extended else MAX_PARTS
    connect_timeout = CONNECT_TIMEOUT_SECONDS
    idle_timeout = IDLE_READ_TIMEOUT_SECONDS

    loop = asyncio.get_running_loop()
    deadline = loop.time() + max_duration

    connector = aiohttp.TCPConnector(
        force_close=True,
        limit=1,
        limit_per_host=1,
        use_dns_cache=False,
    )
    client_timeout = aiohttp.ClientTimeout(
        total=None,
        connect=connect_timeout,
        sock_connect=connect_timeout,
        sock_read=idle_timeout,
    )

    async with aiohttp.ClientSession(
        connector=connector,
        connector_owner=True,
        cookie_jar=aiohttp.DummyCookieJar(),
        trust_env=False,
        auto_decompress=False,
        timeout=client_timeout,
    ) as session:
        # Disable aiohttp's transparent RFC 9112 retry for idempotent GET.
        if hasattr(session, "_retry_connection"):
            session._retry_connection = False

        request_cm: Any = None
        response: Any = None
        parser: MultipartStreamParser | None = None

        try:
            deadline_cm = asyncio.timeout_at(deadline)
            try:
                async with deadline_cm:
                    if loop.time() >= deadline:
                        return OUTCOME_TIME_LIMIT

                    request_cm = session.get(
                        url,
                        headers=headers,
                        allow_redirects=False,
                        max_redirects=0,
                        auto_decompress=False,
                        proxy=None,
                    )
                    try:
                        async with asyncio.timeout(connect_timeout):
                            response = await request_cm.__aenter__()
                    except TimeoutError:
                        if deadline_cm.expired():
                            raise
                        return OUTCOME_TIMEOUT

                    status = response.status
                    if status in (401, 403):
                        return OUTCOME_AUTH_REQUIRED
                    if status != 200:
                        return OUTCOME_HTTP_ERROR

                    if _has_unsupported_content_encoding(response.headers):
                        return OUTCOME_UNSUPPORTED

                    content_types = _header_values(response.headers, "Content-Type")
                    if len(content_types) != 1:
                        return OUTCOME_UNSUPPORTED
                    boundary = parse_multipart_content_type(content_types[0])
                    if boundary is None:
                        return OUTCOME_UNSUPPORTED

                    parser = MultipartStreamParser(
                        boundary,
                        counts,
                        max_parts=max_parts,
                        on_message=on_message,
                        on_live=on_live,
                    )
                    if on_open is not None:
                        on_open()
                    bytes_read = 0

                    while True:
                        if loop.time() >= deadline:
                            return OUTCOME_TIME_LIMIT
                        remaining_bytes = max_bytes - bytes_read
                        if remaining_bytes <= 0:
                            return OUTCOME_SIZE_LIMIT

                        to_read = min(READ_CHUNK_SIZE, remaining_bytes)
                        try:
                            async with asyncio.timeout(idle_timeout):
                                chunk = await response.content.read(to_read)
                        except TimeoutError:
                            if deadline_cm.expired():
                                raise
                            return OUTCOME_TIMEOUT

                        if not chunk:
                            # An explicit closing delimiter is handled after feed().
                            # EOF without even one framed part is inconclusive.
                            return OUTCOME_COMPLETE if parser.completed_parts else OUTCOME_INVALID

                        if len(chunk) > remaining_bytes:
                            chunk = chunk[:remaining_bytes]

                        bytes_read += len(chunk)
                        parser.feed(chunk)

                        if parser.part_limit_reached:
                            return OUTCOME_PART_LIMIT
                        if parser.closed:
                            return OUTCOME_COMPLETE
                        if bytes_read >= max_bytes:
                            return OUTCOME_SIZE_LIMIT

            except TimeoutError:
                if deadline_cm.expired():
                    return OUTCOME_TIME_LIMIT
                return OUTCOME_TIMEOUT
            except (aiohttp.ClientError, OSError):
                return OUTCOME_CONNECTION_ERROR
        finally:
            if parser is not None:
                parser.finish()
            if response is not None:
                response.close()
            if request_cm is not None and response is not None:
                await request_cm.__aexit__(None, None, None)
