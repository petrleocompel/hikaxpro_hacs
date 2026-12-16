"""Classify poll exceptions into fixed, anonymous labels without retaining errors."""

from __future__ import annotations

import socket
import sys
from xml.etree.ElementTree import ParseError as XmlParseError
from xml.parsers.expat import ExpatError

try:
    from ssl import SSLError as StdlibSSLError
except ImportError:  # pragma: no cover - Python builds without SSL
    StdlibSSLError = None  # type: ignore[assignment]

ERROR_TIMEOUT = "timeout"
ERROR_TRANSPORT = "transport"
ERROR_HTTP = "http"
ERROR_RESPONSE = "response"
ERROR_OTHER = "other"

ERROR_KINDS: tuple[str, ...] = (
    ERROR_TIMEOUT,
    ERROR_TRANSPORT,
    ERROR_HTTP,
    ERROR_RESPONSE,
    ERROR_OTHER,
)

_BUILTIN_TRANSPORT_ERRORS: tuple[type[BaseException], ...] = (
    (ConnectionError, socket.gaierror, socket.herror, StdlibSSLError)
    if StdlibSSLError is not None
    else (ConnectionError, socket.gaierror, socket.herror)
)

_BUILTIN_RESPONSE_ERRORS: tuple[type[BaseException], ...] = (
    AssertionError,
    KeyError,
    TypeError,
    ValueError,
    ExpatError,
    XmlParseError,
)

_REQUESTS_TIMEOUT_NAMES = ("Timeout", "ConnectTimeout", "ReadTimeout")
_REQUESTS_HTTP_NAMES = ("HTTPError", "TooManyRedirects")
_REQUESTS_RESPONSE_NAMES = (
    "JSONDecodeError",
    "InvalidJSONError",
    "ContentDecodingError",
)
_REQUESTS_TRANSPORT_NAMES = (
    "ConnectionError",
    "ProxyError",
    "SSLError",
    "ChunkedEncodingError",
    "RetryError",
)
_REQUESTS_BASE_NAMES = ("RequestException",)

_HIKAXPRO_HTTP_NAMES = ("UnexpectedResponseCodeError",)
_HIKAXPRO_RESPONSE_NAMES = ("IncorrectResponseContentError",)


def _unique_modules(*candidates: object) -> tuple[object, ...]:
    modules: list[object] = []
    for mod in candidates:
        if mod is not None and all(mod is not seen for seen in modules):
            modules.append(mod)
    return tuple(modules)


def _current_requests_exceptions() -> tuple[object, ...]:
    return _unique_modules(
        sys.modules.get("requests.exceptions"),
        getattr(sys.modules.get("requests"), "exceptions", None),
    )


def _current_hikaxpro_errors() -> tuple[object, ...]:
    return _unique_modules(
        getattr(sys.modules.get("hikaxpro"), "errors", None),
        sys.modules.get("hikaxpro.errors"),
    )


# Capture any already-loaded real or stubbed modules without eager imports.
_LOADED_REQUESTS_EXCEPTIONS: tuple[object, ...] = _current_requests_exceptions()
_LOADED_HIKAXPRO_ERRORS: tuple[object, ...] = _current_hikaxpro_errors()


def _types_from(
    modules: tuple[object, ...], names: tuple[str, ...]
) -> tuple[type[BaseException], ...]:
    found: list[type[BaseException]] = []
    for mod in modules:
        for name in names:
            cls = getattr(mod, name, None)
            if isinstance(cls, type) and issubclass(cls, BaseException):
                found.append(cls)
    return tuple(found)


def classify_error(exc: Exception) -> str:
    """Return one fixed label from ERROR_KINDS based solely on exception types."""
    req_mods = _unique_modules(
        *_current_requests_exceptions(), *_LOADED_REQUESTS_EXCEPTIONS
    )
    hik_mods = _unique_modules(
        *_current_hikaxpro_errors(), *_LOADED_HIKAXPRO_ERRORS
    )

    if (
        isinstance(exc, TimeoutError)
        or isinstance(exc, _types_from(hik_mods, ("RequestTimeout",)))
        or isinstance(exc, _types_from(req_mods, _REQUESTS_TIMEOUT_NAMES))
    ):
        return ERROR_TIMEOUT

    if isinstance(exc, _types_from(hik_mods, _HIKAXPRO_HTTP_NAMES)) or isinstance(
        exc, _types_from(req_mods, _REQUESTS_HTTP_NAMES)
    ):
        return ERROR_HTTP

    if isinstance(exc, _types_from(hik_mods, _HIKAXPRO_RESPONSE_NAMES)) or isinstance(
        exc, _types_from(req_mods, _REQUESTS_RESPONSE_NAMES)
    ):
        return ERROR_RESPONSE

    if (
        isinstance(exc, _BUILTIN_TRANSPORT_ERRORS)
        or isinstance(exc, _types_from(hik_mods, ("Unreachable",)))
        or isinstance(exc, _types_from(req_mods, _REQUESTS_TRANSPORT_NAMES))
    ):
        return ERROR_TRANSPORT

    # Intercept remaining RequestException subclasses (e.g. InvalidURL,
    # StreamConsumedError) before builtin ValueError/TypeError checks.
    if isinstance(exc, _types_from(req_mods, _REQUESTS_BASE_NAMES)):
        return ERROR_OTHER

    if isinstance(exc, _BUILTIN_RESPONSE_ERRORS):
        return ERROR_RESPONSE

    return ERROR_OTHER
