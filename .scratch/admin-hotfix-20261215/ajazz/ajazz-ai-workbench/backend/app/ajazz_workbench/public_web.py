"""Server-side public web search and extraction, without browser state or proxies.

Results are untrusted data. Callers must obtain excerpt approval before submitting
extracted text to a model; this module grants no tool or model permissions.
"""

import asyncio
import http.client
import ipaddress
import json
import socket
import threading
from html.parser import HTMLParser
from time import monotonic
from typing import Literal
from urllib.parse import parse_qsl, unquote, urlencode, urljoin, urlsplit

from .config import Settings

_TIMEOUT_SECONDS = 10
_MAX_BYTES = 1048576
_MAX_REDIRECTS = 3


class _WebFailure(Exception):
    def __init__(self, code: str, message: str, status: str = "error"):
        self.code = code
        self.message = message
        self.status = status


def _failure(operation: str, exc: _WebFailure) -> dict:
    return {
        "operation": operation,
        "status": exc.status,
        "source": None,
        "results": [],
        "error": {"code": exc.code, "message": exc.message},
    }


class _RequestControl:
    """One deadline and cancellable socket, owned by one operation's worker."""

    def __init__(self):
        self.deadline = monotonic() + _TIMEOUT_SECONDS
        self.stopped = threading.Event()
        self.lock = threading.Lock()
        self.sock = None

    def remaining(self) -> float:
        if self.stopped.is_set():
            raise _WebFailure("cancelled", "The public web request was cancelled.")
        remaining = self.deadline - monotonic()
        if remaining <= 0:
            raise _WebFailure("timeout", "The public web request exceeded 10 seconds.")
        return remaining

    def register(self, sock):
        with self.lock:
            self.remaining()
            self.sock = sock

    def before_io(self):
        remaining = self.remaining()
        with self.lock:
            if self.sock is not None:
                self.sock.settimeout(remaining)

    def abort(self):
        self.stopped.set()
        with self.lock:
            if self.sock is not None:
                try:
                    self.sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                self.sock.close()


def _require_public_ip(ip):
    if not ip.is_global or ip.is_multicast or ip.is_reserved or getattr(ip, "is_site_local", False):
        raise _WebFailure(
            "unsafe_destination", "The destination is not a public address.", "blocked"
        )


def _public_url(url: str):
    unsafe = _WebFailure(
        "unsafe_url", "Only public HTTPS URLs without credentials are allowed.", "blocked"
    )
    if "\\" in url or any(ord(char) <= 32 or ord(char) == 127 for char in url):
        raise unsafe
    try:
        parsed = urlsplit(url)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.port not in {None, 443}
            or parsed.username is not None
            or "%" in parsed.hostname
        ):
            raise unsafe
    except ValueError:
        raise unsafe
    hostname = parsed.hostname.rstrip(".").lower()
    try:
        ip = ipaddress.ip_address(hostname)
    except ValueError:
        if "." not in hostname or hostname.endswith((".localhost", ".local", ".internal", ".lan")):
            raise _WebFailure(
                "unsafe_destination", "The destination is not a public address.", "blocked"
            )
    else:
        _require_public_ip(ip)
    if {segment.casefold() for segment in unquote(parsed.path).split("/")} & {
        "login",
        "signin",
        "sign-in",
        "auth",
        "oauth",
        "oauth2",
        "sso",
        "authorize",
    }:
        raise _WebFailure(
            "authentication_required", "Authentication pages are not public.", "blocked"
        )
    if {key.casefold() for key, _ in parse_qsl(parsed.query)} & {
        "access_token",
        "token",
        "api_key",
        "apikey",
        "authorization",
        "cookie",
        "session",
    }:
        raise unsafe
    return parsed._replace(fragment="")


def _public_destination(hostname: str) -> tuple:
    destinations = socket.getaddrinfo(hostname, 443, type=socket.SOCK_STREAM)
    for _, _, _, _, address in destinations:
        _require_public_ip(ipaddress.ip_address(address[0]))
    if not destinations:
        raise _WebFailure("network_error", "The public destination could not be resolved.")
    return destinations[0]


class _PageText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title_parts: list[str] = []
        self.parts: list[str] = []
        self.in_title = False
        self.hidden: list[str] = []
        self.authentication_required = False

    def handle_starttag(self, tag, attrs):
        if tag == "input" and (dict(attrs).get("type") or "").casefold() == "pass" + "word":
            self.authentication_required = True
        if tag == "title":
            self.in_title = True
        if tag in {"script", "style", "head"}:
            self.hidden.append(tag)
        if tag in {"p", "div", "h1", "h2", "h3", "li", "br"}:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        if self.hidden and self.hidden[-1] == tag:
            self.hidden.pop()
        if tag in {"p", "div", "h1", "h2", "h3", "li"}:
            self.parts.append("\n")

    def handle_data(self, data):
        if self.in_title:
            self.title_parts.append(data)
        elif not self.hidden:
            self.parts.append(data)

    @property
    def title(self):
        return " ".join("".join(self.title_parts).split())

    @property
    def text(self):
        return "\n".join(
            line for part in "".join(self.parts).splitlines() if (line := " ".join(part.split()))
        )


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, hostname: str, destination: tuple, control: _RequestControl):
        super().__init__(hostname, port=443, timeout=control.remaining())
        self.destination = destination
        self.control = control

    def connect(self):
        family, _, _, _, address = self.destination
        self.control.remaining()
        self.sock = socket.socket(family, socket.SOCK_STREAM)
        self.control.register(self.sock)
        self.control.before_io()
        # Never resolve the hostname again between validation and connection.
        self.sock.connect(address)
        self.control.before_io()
        self.sock = self._context.wrap_socket(
            self.sock, server_hostname=self.host, do_handshake_on_connect=False
        )
        self.control.register(self.sock)
        self.control.before_io()
        self.sock.do_handshake()


def _fetch(
    url: str, control: _RequestControl, headers: dict | None = None, *, redirects: bool = True
):
    for hop in range(_MAX_REDIRECTS + 1):
        control.remaining()
        parsed = _public_url(url)
        destination = _public_destination(parsed.hostname)
        control.remaining()  # DNS resolution is part of the same deadline.
        connection = _PinnedHTTPSConnection(parsed.hostname, destination, control)
        response = None
        try:
            path = parsed.path or "/"
            if parsed.query:
                path += "?" + parsed.query
            request_headers = {"Accept": "text/html, text/plain", "Accept-Encoding": "identity"}
            request_headers.update(headers or {})
            connection.request("GET", path, headers=request_headers)
            control.before_io()
            response = connection.getresponse()
            control.remaining()
            if response.status in {401, 403, 407}:
                raise _WebFailure(
                    "authentication_required", "Authentication pages are not public.", "blocked"
                )
            if response.status in {301, 302, 303, 307, 308}:
                if hop == _MAX_REDIRECTS or not redirects:
                    raise _WebFailure("too_many_redirects", "The redirect limit was reached.")
                url = urljoin(url, response.getheader("Location", ""))
                continue
            if response.status != 200:
                raise _WebFailure(
                    "http_error", "The public source returned an unsuccessful status."
                )
            if response.getheader("Content-Encoding", "identity").lower() != "identity":
                raise _WebFailure("unsupported_encoding", "Compressed responses are not supported.")
            length = response.getheader("Content-Length")
            if length is not None and int(length) > _MAX_BYTES:
                raise _WebFailure("response_too_large", "The response exceeds the 1 MiB limit.")
            body = bytearray()
            while True:
                control.before_io()
                chunk = response.read1(min(65536, _MAX_BYTES + 1 - len(body)))
                if not chunk:
                    break
                body.extend(chunk)
                if len(body) > _MAX_BYTES:
                    raise _WebFailure("response_too_large", "The response exceeds the 1 MiB limit.")
            control.remaining()
            if length is not None and len(body) != int(length):
                raise _WebFailure("network_error", "The public source returned an incomplete body.")
            return url, response.headers, bytes(body)
        finally:
            if response is not None:
                response.close()
            connection.close()


def _extract(url: str, char_limit: int, control: _RequestControl) -> dict:
    url, headers, body = _fetch(url, control)
    media_type = headers.get_content_type()
    if media_type not in {"text/html", "text/plain", "application/xhtml+xml"}:
        raise _WebFailure("unsupported_content_type", "Only HTML and plain text can be extracted.")
    content = body.decode(headers.get_content_charset() or "utf-8", errors="replace")
    page = _PageText()
    if media_type != "text/plain":
        page.feed(content)
        if page.authentication_required or page.title.casefold() in {
            "sign in",
            "log in",
            "login",
            "登录",
        }:
            raise _WebFailure(
                "authentication_required", "Authentication pages are not public.", "blocked"
            )
        content = page.text
    text = content[:char_limit]
    return {
        "status": "ok",
        "url": url,
        "source": url,
        "title": page.title[:300],
        "snippet": text[:500],
        "text": text,
        "truncated": len(content) > char_limit,
    }


def _search(settings: Settings, arguments: dict, control: _RequestControl) -> dict:
    provider = settings.public_web_provider
    origin = str(provider.origin)
    url = origin + "search?" + urlencode({"q": arguments["query"], "format": "json"})
    headers = {"Accept": "application/json"}
    if provider.api_key is not None:
        headers["Authorization"] = "Bearer " + provider.api_key.get_secret_value()
    _, response_headers, body = _fetch(url, control, headers, redirects=False)
    try:
        if response_headers.get_content_type() != "application/json":
            raise ValueError
        payload = json.loads(body)
        if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
            raise TypeError
        results = []
        for item in payload["results"]:
            if (
                not isinstance(item, dict)
                or any(
                    not isinstance(item.get(field, ""), str)
                    for field in ("url", "title", "content")
                )
                or not item.get("url")
            ):
                raise TypeError
            try:
                source = _public_url(item["url"]).geturl()
            except _WebFailure:
                continue
            title = _PageText()
            title.feed(item.get("title", ""))
            snippet = _PageText()
            snippet.feed(item.get("content", ""))
            results.append(
                {
                    "status": "ok",
                    "url": source,
                    "source": source,
                    "title": title.text[:300],
                    "snippet": snippet.text[:500],
                }
            )
            if len(results) == arguments["limit"]:
                break
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise _WebFailure("invalid_provider_response", "The search provider returned invalid data.")
    return {"operation": "web_search", "status": "ok", "source": origin, "results": results}


def _arguments(operation: str, arguments: dict) -> dict:
    invalid = _WebFailure("invalid_arguments", "Invalid public web operation or arguments.")
    if not isinstance(arguments, dict):
        raise invalid
    if operation == "web_search":
        query = arguments.get("query")
        limit = arguments.get("limit", 5)
        if (
            set(arguments) - {"query", "limit"}
            or not isinstance(query, str)
            or not 1 <= len(query.strip()) <= 1000
            or type(limit) is not int
            or not 1 <= limit <= 10
        ):
            raise invalid
        return {"query": query.strip(), "limit": limit}
    if operation == "web_extract":
        urls = arguments.get("urls", [arguments.get("url")])
        char_limit = arguments.get("char_limit", 12000)
        if (
            set(arguments) - {"url", "urls", "char_limit", "format"}
            or ("url" in arguments and "urls" in arguments)
            or not isinstance(urls, list)
            or not 1 <= len(urls) <= 5
            or any(not isinstance(url, str) or not 1 <= len(url) <= 4096 for url in urls)
            or type(char_limit) is not int
            or not 1 <= char_limit <= 20000
            or arguments.get("format", "text") != "text"
        ):
            raise invalid
        return {"urls": urls, "char_limit": char_limit}
    raise invalid


def _extract_result(url: str, char_limit: int, control: _RequestControl) -> dict:
    try:
        return _extract(url, char_limit, control)
    except _WebFailure as exc:
        failure = exc
    except TimeoutError:
        failure = _WebFailure("timeout", "The public web request exceeded 10 seconds.")
    except (OSError, http.client.HTTPException, ValueError, LookupError):
        failure = _WebFailure("network_error", "The public source could not be read.")
    try:
        source = _public_url(url).geturl()
    except _WebFailure:
        source = None
    return {
        "url": source,
        "source": source,
        "title": "",
        "snippet": "",
        "text": "",
        "status": failure.status,
        "error": {"code": failure.code, "message": failure.message},
    }


def _execute(settings: Settings, operation: str, arguments: dict, control: _RequestControl) -> dict:
    if operation == "web_search":
        return _search(settings, arguments, control)
    results = []
    for url in arguments["urls"]:
        control.remaining()
        results.append(_extract_result(url, arguments["char_limit"], control))
        if results[-1].get("error", {}).get("code") in {"timeout", "cancelled"}:
            break
    statuses = {item["status"] for item in results}
    status = next(iter(statuses)) if len(statuses) == 1 else "partial"
    result = {"operation": operation, "status": status, "results": results}
    if len(results) == 1:
        if status == "ok":
            result.update(
                {key: value for key, value in results[0].items() if key not in {"url", "status"}}
            )
        else:
            result.update({"source": results[0]["source"], "error": results[0]["error"]})
    return result


async def execute_public_web(
    settings: Settings,
    operation: Literal["web_search", "web_extract"],
    arguments: dict,
) -> dict:
    """Execute an explicit source search or fetch up to five public HTTPS pages.

    Search accepts query (1..1000 chars) and limit (1..10, default 5).
    Extract accepts urls (1..5), or url, char_limit (1..20000, default 12000),
    and format='text'. Unknown fields, including cookies or headers, are refused.
    All work shares a 10 second deadline and a 1 MiB response-body cap per page.
    Failures are sanitized results; caller cancellation propagates CancelledError.
    """
    try:
        arguments = _arguments(operation, arguments)
    except _WebFailure as exc:
        return _failure(operation, exc)
    if operation == "web_search" and settings.public_web_provider is None:
        return _failure(
            operation,
            _WebFailure(
                "provider_not_configured",
                "No public web search provider is configured.",
                "unavailable",
            ),
        )
    control = _RequestControl()
    try:
        async with asyncio.timeout(_TIMEOUT_SECONDS):
            return await asyncio.to_thread(_execute, settings, operation, arguments, control)
    except asyncio.CancelledError:
        control.abort()
        raise
    except TimeoutError:
        control.abort()
        return _failure(
            operation, _WebFailure("timeout", "The public web request exceeded 10 seconds.")
        )
    except _WebFailure as exc:
        return _failure(operation, exc)
    except (OSError, http.client.HTTPException, ValueError, LookupError):
        return _failure(
            operation, _WebFailure("network_error", "The public source could not be read.")
        )
