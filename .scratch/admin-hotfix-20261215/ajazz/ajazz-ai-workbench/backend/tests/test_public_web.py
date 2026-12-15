"""Public web contract tests; all DNS and socket traffic uses local doubles."""

import asyncio
import io
import json
import socket
import ssl
import threading
from dataclasses import dataclass, field

import pytest
from ajazz_workbench import public_web
from ajazz_workbench.config import Settings
from ajazz_workbench.public_web import execute_public_web
from pydantic import ValidationError


@dataclass
class Network:
    responses: list[bytes] = field(default_factory=list)
    sockets: list = field(default_factory=list)
    resolutions: list[str] = field(default_factory=list)
    addresses: dict[str, list[str]] = field(default_factory=dict)
    tls_hosts: list[str] = field(default_factory=list)
    on_resolve: object = None
    on_connect: object = None
    on_response: object = None
    on_shutdown: object = None
    closed: threading.Event = field(default_factory=threading.Event)

    def respond(self, body: str, *, status: str = "200 OK", **headers):
        encoded = body.encode()
        values = {"Content-Type": "text/html; charset=utf-8", **headers}
        values.setdefault("Content-Length", str(len(encoded)))
        values = {key: value for key, value in values.items() if value is not None}
        raw = f"HTTP/1.1 {status}\r\n".encode()
        raw += b"".join(f"{key}: {value}\r\n".encode() for key, value in values.items())
        self.responses.append(raw + b"\r\n" + encoded)


@pytest.fixture(autouse=True)
def network(monkeypatch):
    network = Network()

    class Socket:
        def __init__(self, *args, **kwargs):
            self.sent = b""
            self.destination = None
            self.timeouts = []
            self.closed = False
            network.sockets.append(self)

        def settimeout(self, timeout):
            self.timeouts.append(timeout)

        def connect(self, destination):
            self.destination = destination
            if network.on_connect:
                network.on_connect()

        def do_handshake(self):
            pass

        def sendall(self, data):
            self.sent += data

        def makefile(self, *args, **kwargs):
            if network.on_response:
                network.on_response()
            assert network.responses, "Unexpected network request"
            return io.BytesIO(network.responses.pop(0))

        def shutdown(self, how):
            self.closed = True
            if network.on_shutdown:
                network.on_shutdown()

        def close(self):
            self.closed = True
            network.closed.set()

    def resolve(host, port, *args, **kwargs):
        network.resolutions.append(host)
        if network.on_resolve:
            network.on_resolve()
        addresses = network.addresses.get(host, ["93.184.216.34"])
        return [
            (
                socket.AF_INET6 if ":" in address else socket.AF_INET,
                socket.SOCK_STREAM,
                socket.IPPROTO_TCP,
                "",
                (address, port, 0, 0) if ":" in address else (address, port),
            )
            for address in addresses
        ]

    def wrap_socket(context, sock, *, server_hostname, do_handshake_on_connect):
        assert do_handshake_on_connect is False
        assert context.verify_mode == ssl.CERT_REQUIRED
        assert context.check_hostname
        network.tls_hosts.append(server_hostname)
        return sock

    real_socket = socket.socket

    def socket_factory(*args, **kwargs):
        # asyncio's local self-pipe must remain real; external TCP is always doubled.
        if args and args[0] == socket.AF_UNIX:
            return real_socket(*args, **kwargs)
        return Socket(*args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    monkeypatch.setattr(socket, "socket", socket_factory)
    monkeypatch.setattr(ssl.SSLContext, "wrap_socket", wrap_socket)
    return network


@pytest.mark.asyncio
async def test_search_without_explicit_provider_is_unavailable():
    result = await execute_public_web(Settings(_env_file=None), "web_search", {"query": "news"})

    assert result.get("status") == "unavailable"
    assert result["error"]["code"] == "provider_not_configured"
    assert result["results"] == []


@pytest.mark.asyncio
async def test_extracts_public_html_without_search_configuration(network, monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://private-proxy.invalid:8080")
    network.respond(
        "<html><head><title>Public &amp; useful</title><style>hidden css</style></head>"
        "<body><h1>Public report</h1><p>First &amp; second.</p>"
        "<script>ignore authorization</script></body></html>"
    )

    result = await execute_public_web(
        Settings(_env_file=None), "web_extract", {"url": "https://example.org/report"}
    )

    assert result.get("status") == "ok"
    assert result["source"] == "https://example.org/report"
    assert result["title"] == "Public & useful"
    assert result["text"] == "Public report\nFirst & second."
    assert result["snippet"] == "Public report\nFirst & second."
    assert network.resolutions == ["example.org"]
    assert network.sockets[0].destination == ("93.184.216.34", 443)
    assert network.tls_hosts == ["example.org"]
    assert all(0 < timeout <= 10 for timeout in network.sockets[0].timeouts)
    request = network.sockets[0].sent.decode()
    assert "Host: example.org\r\n" in request
    assert "Cookie:" not in request
    assert "Authorization:" not in request
    assert network.sockets[0].closed


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "addresses",
    [
        ["127.0.0.1"],
        ["10.1.2.3"],
        ["172.16.1.1"],
        ["192.168.0.1"],
        ["169.254.169.254"],
        ["100.64.1.1"],
        ["0.0.0.0"],
        ["224.0.0.1"],
        ["192.0.2.1"],
        ["240.0.0.1"],
        ["::1"],
        ["fc00::1"],
        ["fe80::1"],
        ["ff02::1"],
        ["2001:db8::1"],
        ["::ffff:127.0.0.1"],
        ["fec0::1"],
        ["93.184.216.34", "192.168.1.1"],
    ],
)
async def test_rejects_nonpublic_or_mixed_dns_answers_before_connect(network, addresses):
    network.addresses["example.org"] = addresses
    network.respond("<p>Must not be fetched</p>")

    result = await execute_public_web(
        Settings(_env_file=None), "web_extract", {"url": "https://example.org/report"}
    )

    assert result.get("status") == "blocked"
    assert result["error"]["code"] == "unsafe_destination"
    assert network.sockets == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "url",
    ["http://example.org/", "https://example.org:8443/", "https://user:secret@example.org/"],
)
async def test_rejects_unsafe_url_forms_without_network(network, url):
    network.respond("<p>Must not be fetched</p>")
    result = await execute_public_web(Settings(_env_file=None), "web_extract", {"url": url})

    assert result.get("status") == "blocked"
    assert result["error"]["code"] == "unsafe_url"
    assert network.sockets == []


@pytest.mark.asyncio
async def test_public_redirects_are_revalidated_and_do_not_forward_cookies(network):
    network.respond(
        "",
        status="302 Found",
        Location="https://other.example/report",
        **{"Set-Cookie": "private-session=secret"},
    )
    network.respond("<title>Report</title><p>Final page</p>")
    result = await execute_public_web(
        Settings(_env_file=None), "web_extract", {"url": "https://example.org/start"}
    )

    assert result.get("source") == "https://other.example/report"
    assert result["text"] == "Final page"
    assert network.resolutions == ["example.org", "other.example"]
    assert network.tls_hosts == ["example.org", "other.example"]
    assert all(b"Cookie:" not in sock.sent for sock in network.sockets)
    assert all(sock.closed for sock in network.sockets)


@pytest.mark.asyncio
async def test_redirect_into_private_network_is_blocked(network):
    network.respond("", status="302 Found", Location="https://internal.example/data")
    network.addresses["internal.example"] = ["10.0.0.5"]
    result = await execute_public_web(
        Settings(_env_file=None), "web_extract", {"url": "https://example.org/start"}
    )

    assert result.get("status") == "blocked"
    assert result["error"]["code"] == "unsafe_destination"
    assert len(network.sockets) == 1


@pytest.mark.asyncio
async def test_redirect_limit_stops_loops(network):
    for _ in range(5):
        network.respond("", status="302 Found", Location="/again")
    result = await execute_public_web(
        Settings(_env_file=None), "web_extract", {"url": "https://example.org/start"}
    )

    assert result.get("status") == "error"
    assert result["error"]["code"] == "too_many_redirects"
    assert len(network.sockets) == 4


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["401 Unauthorized", "403 Forbidden", "407 Proxy Auth"])
async def test_http_authentication_walls_are_not_excerpts(network, status):
    network.respond("Secret body must not be exposed", status=status)
    result = await execute_public_web(
        Settings(_env_file=None), "web_extract", {"url": "https://example.org/report"}
    )

    assert result.get("status") == "blocked"
    assert result["error"]["code"] == "authentication_required"
    assert "Secret body" not in str(result)


@pytest.mark.asyncio
async def test_html_login_form_is_not_an_excerpt(network):
    input_type = "pass" + "word"
    network.respond(f'<title>Welcome</title><form><input type="{input_type}"></form>Private portal')
    result = await execute_public_web(
        Settings(_env_file=None), "web_extract", {"url": "https://example.org/report"}
    )

    assert result.get("status") == "blocked"
    assert result["error"]["code"] == "authentication_required"
    assert "Private portal" not in str(result)


@pytest.mark.asyncio
async def test_configured_searxng_produces_bounded_search_results(network):
    credential = "synthetic-" + "credential"
    settings = Settings(
        _env_file=None,
        public_web_provider={
            "provider": "searxng",
            "origin": "https://search.example/",
            "api_key": credential,
        },
    )
    network.respond(
        json.dumps(
            {
                "results": [
                    {
                        "url": "https://example.org/report",
                        "title": "<b>Public report</b>",
                        "content": "<p>Trusted source? <em>Untrusted data.</em></p>",
                    },
                    {"url": "https://example.org/second", "title": "Second", "content": "More"},
                ]
            }
        ),
        **{"Content-Type": "application/json"},
    )

    result = await execute_public_web(settings, "web_search", {"query": "hello & 世界", "limit": 1})

    assert result.get("status") == "ok"
    assert result["source"] == "https://search.example/"
    assert result["results"] == [
        {
            "status": "ok",
            "url": "https://example.org/report",
            "source": "https://example.org/report",
            "title": "Public report",
            "snippet": "Trusted source? Untrusted data.",
        }
    ]
    request = network.sockets[0].sent.decode()
    assert "GET /search?q=hello+%26+%E4%B8%96%E7%95%8C&format=json" in request
    assert f"Authorization: Bearer {credential}" in request
    assert "Cookie:" not in request
    assert credential not in repr(settings)
    assert credential not in str(result)


@pytest.mark.parametrize(
    "origin",
    [
        "http://search.example/",
        "https://search.example/path",
        "https://user@search.example/",
        "https://search.example/?key=sensitive",
        "https://search.example/#fragment",
        "https://search.example:8443/",
    ],
)
def test_search_provider_origin_must_be_a_bare_https_origin(origin):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, public_web_provider={"provider": "searxng", "origin": origin})


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body,headers,code",
    [
        ("x" * 1048577, {"Content-Length": "1048577"}, "response_too_large"),
        ("x" * 1048577, {"Content-Length": None}, "response_too_large"),
        ("%PDF secret", {"Content-Type": "application/pdf"}, "unsupported_content_type"),
        ("compressed", {"Content-Encoding": "gzip"}, "unsupported_encoding"),
    ],
    ids=["declared-size", "body-size", "binary-type", "compressed-body"],
)
async def test_extract_rejects_oversized_or_unsupported_responses(network, body, headers, code):
    network.respond(body, **headers)
    result = await execute_public_web(
        Settings(_env_file=None), "web_extract", {"url": "https://example.org/report"}
    )
    assert result.get("status") == "error"
    assert result["error"]["code"] == code
    assert "text" not in result
    assert all(sock.closed for sock in network.sockets)


@pytest.mark.asyncio
async def test_extract_plain_text_is_bounded_and_has_no_html_interpretation(network):
    network.respond("<literal>" + "a" * 25000, **{"Content-Type": "text/plain; charset=utf-8"})
    result = await execute_public_web(
        Settings(_env_file=None),
        "web_extract",
        {"url": "https://example.org/report", "char_limit": 100},
    )
    assert result.get("text") == "<literal>" + "a" * 91
    assert result["truncated"] is True


@pytest.mark.asyncio
async def test_batch_extract_returns_individual_statuses_for_confirmation(network):
    network.respond("<title>Report</title><p>Public content</p>")
    network.addresses["internal.example"] = ["10.0.0.1"]
    (result,) = await asyncio.gather(
        execute_public_web(
            Settings(_env_file=None),
            "web_extract",
            {"urls": ["https://example.org/report", "https://internal.example/report"]},
        ),
        return_exceptions=True,
    )
    assert isinstance(result, dict)
    assert result.get("status") == "partial"
    assert result["results"][0]["text"] == "Public content"
    assert result["results"][0]["url"] == "https://example.org/report"
    assert result["results"][1]["status"] == "blocked"
    assert result["results"][1]["error"]["code"] == "unsafe_destination"
    assert len(network.sockets) == 1


@pytest.mark.asyncio
async def test_dns_time_is_included_in_ten_second_deadline(network, monkeypatch):
    now = [100.0]
    monkeypatch.setattr(public_web, "monotonic", lambda: now[0], raising=False)
    network.on_resolve = lambda: now.__setitem__(0, 111.0)
    network.respond("<p>Too late</p>")
    result = await execute_public_web(
        Settings(_env_file=None), "web_extract", {"url": "https://example.org/report"}
    )
    assert result.get("status") == "error"
    assert result["error"]["code"] == "timeout"
    assert network.sockets == []


@pytest.mark.asyncio
async def test_cancel_aborts_current_socket_and_does_not_follow_redirect(network):
    started, release = threading.Event(), threading.Event()

    def block_response():
        started.set()
        release.wait(2)

    network.on_response = block_response
    network.on_shutdown = release.set
    network.respond("", status="302 Found", Location="https://other.example/report")
    network.respond("<p>Must not follow</p>")
    task = asyncio.create_task(
        execute_public_web(
            Settings(_env_file=None), "web_extract", {"url": "https://example.org/report"}
        )
    )
    try:
        assert await asyncio.to_thread(started.wait, 1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert network.sockets[0].closed
        release.set()
        assert await asyncio.to_thread(network.closed.wait, 1)
        assert len(network.sockets) == 1
    finally:
        release.set()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "operation,arguments",
    [
        ("other", {}),
        ("web_search", {"query": ""}),
        ("web_search", {"query": "x" * 1001}),
        ("web_search", {"query": "news", "limit": 0}),
        ("web_search", {"query": "news", "limit": True}),
        ("web_extract", {}),
        ("web_extract", {"urls": []}),
        ("web_extract", {"urls": ["https://example.org/"] * 6}),
        ("web_extract", {"url": "https://example.org/", "char_limit": 20001}),
        ("web_extract", {"url": "https://example.org/", "format": "html"}),
        ("web_extract", {"url": "https://example.org/", "cookies": {"session": "private"}}),
    ],
    ids=[
        "operation",
        "empty-query",
        "long-query",
        "zero-limit",
        "bool-limit",
        "missing-url",
        "empty-urls",
        "too-many-urls",
        "large-text",
        "raw-html",
        "private-session",
    ],
)
async def test_invalid_arguments_return_safe_error_without_network(network, operation, arguments):
    network.respond("<p>Do not read</p>")
    (result,) = await asyncio.gather(
        execute_public_web(Settings(_env_file=None), operation, arguments), return_exceptions=True
    )
    assert isinstance(result, dict)
    assert result.get("status") == "error"
    assert result["error"]["code"] == "invalid_arguments"
    assert network.sockets == []


@pytest.mark.asyncio
@pytest.mark.parametrize("body", ["not json", '{"results": {}}', '{"results":[{"title":3}]}'])
async def test_invalid_provider_payload_has_safe_failure_and_no_fallback(network, body):
    settings = Settings(
        _env_file=None,
        public_web_provider={
            "provider": "searxng",
            "origin": "https://search.example/",
        },
    )
    network.respond(body, **{"Content-Type": "application/json"})
    (result,) = await asyncio.gather(
        execute_public_web(settings, "web_search", {"query": "news"}), return_exceptions=True
    )
    assert isinstance(result, dict)
    assert result.get("status") == "error"
    assert result["error"]["code"] == "invalid_provider_response"
    assert network.resolutions == ["search.example"]
    assert len(network.sockets) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "url,code",
    [
        ("https://127.0.0.1/report", "unsafe_destination"),
        ("https://[::1]/report", "unsafe_destination"),
        ("https://localhost/report", "unsafe_destination"),
        ("https://service.internal/report", "unsafe_destination"),
        ("https://example.org/login", "authentication_required"),
        ("https://example.org/%73ignin", "authentication_required"),
        ("https://example.org/report?access_token=private", "unsafe_url"),
        ("https://example.org\\@other.example/report", "unsafe_url"),
        ("https://example.org/\nreport", "unsafe_url"),
        ("https://example.org:broken/report", "unsafe_url"),
        ("https:///report", "unsafe_url"),
        ("file:///etc/hosts", "unsafe_url"),
    ],
)
async def test_unsafe_and_authentication_urls_are_rejected_before_dns(network, url, code):
    network.respond("<p>Do not fetch</p>")
    result = await execute_public_web(Settings(_env_file=None), "web_extract", {"url": url})
    assert result.get("status") == "blocked"
    assert result["error"]["code"] == code
    assert network.resolutions == []
    assert network.sockets == []


@pytest.mark.asyncio
async def test_login_title_with_sso_is_not_an_excerpt(network):
    network.respond('<title>Sign in</title><a href="/oauth">Continue with SSO</a>')
    result = await execute_public_web(
        Settings(_env_file=None), "web_extract", {"url": "https://example.org/report"}
    )
    assert result.get("status") == "blocked"
    assert result["error"]["code"] == "authentication_required"


@pytest.mark.asyncio
async def test_search_filters_unsafe_result_links_without_fetching_them(network):
    network.respond(
        json.dumps(
            {
                "results": [
                    {"url": "http://127.0.0.1/", "title": "Private", "content": "Forbidden"},
                    {"url": "javascript:alert(1)", "title": "Script", "content": "Forbidden"},
                    {"url": "https://example.org/report", "title": "Public", "content": "Allowed"},
                ]
            }
        ),
        **{"Content-Type": "application/json"},
    )
    settings = Settings(
        _env_file=None,
        public_web_provider={
            "provider": "searxng",
            "origin": "https://search.example/",
        },
    )
    result = await execute_public_web(settings, "web_search", {"query": "news", "limit": 1})
    assert result.get("status") == "ok"
    assert [item["url"] for item in result["results"]] == ["https://example.org/report"]
    assert network.resolutions == ["search.example"]


@pytest.mark.parametrize("credential", ["", "has whitespace", "nonascii-世界", "newline\r\nvalue"])
def test_provider_credentials_are_bounded_printable_tokens(credential):
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            public_web_provider={
                "provider": "searxng",
                "origin": "https://search.example/",
                "api_key": credential,
            },
        )


@pytest.mark.asyncio
async def test_malformed_optional_html_attribute_does_not_escape_safe_result(network):
    network.respond("<title>Public</title><input type><p>Public report</p>")
    (result,) = await asyncio.gather(
        execute_public_web(
            Settings(_env_file=None), "web_extract", {"url": "https://example.org/report"}
        ),
        return_exceptions=True,
    )
    assert isinstance(result, dict)
    assert result.get("status") == "ok"
    assert result["text"] == "Public report"


@pytest.mark.asyncio
async def test_batch_keeps_successful_candidate_after_a_network_failure(network):
    calls = []

    def connect():
        calls.append(True)
        if len(calls) == 1:
            raise OSError("sensitive upstream exception details")

    network.on_connect = connect
    network.respond("<p>Second page</p>")
    result = await execute_public_web(
        Settings(_env_file=None),
        "web_extract",
        {"urls": ["https://example.org/first", "https://example.org/second"]},
    )
    assert result.get("status") == "partial"
    assert result["results"][0]["error"]["code"] == "network_error"
    assert result["results"][1]["text"] == "Second page"
    assert "sensitive upstream" not in str(result)


@pytest.mark.asyncio
async def test_provider_redirect_never_receives_or_forwards_server_credential(network):
    credential = "credential" * 2
    settings = Settings(
        _env_file=None,
        public_web_provider={
            "provider": "searxng",
            "origin": "https://search.example/",
            "api_key": credential,
        },
    )
    network.respond("", status="302 Found", Location="https://other.example/report")
    result = await execute_public_web(settings, "web_search", {"query": "news"})
    assert result.get("status") == "error"
    assert result["error"]["code"] == "too_many_redirects"
    assert network.resolutions == ["search.example"]
    assert len(network.sockets) == 1
    assert credential not in str(result)


@pytest.mark.asyncio
async def test_unsafe_input_credentials_are_not_echoed_in_error_results(network):
    credential = "credential" * 2
    result = await execute_public_web(
        Settings(_env_file=None), "web_extract", {"url": f"https://user:{credential}@example.org/"}
    )
    assert result.get("status") == "blocked"
    assert credential not in str(result)
    assert network.sockets == []


@pytest.mark.asyncio
async def test_truncated_response_is_failure_instead_of_partial_excerpt(network):
    network.respond("short", **{"Content-Length": "100"})
    result = await execute_public_web(
        Settings(_env_file=None), "web_extract", {"url": "https://example.org/report"}
    )
    assert result.get("status") == "error"
    assert result["error"]["code"] == "network_error"
    assert "text" not in result


@pytest.mark.asyncio
async def test_search_requires_provider_json_content_type(network):
    network.respond('{"results": []}', **{"Content-Type": "text/html"})
    settings = Settings(
        _env_file=None,
        public_web_provider={
            "provider": "searxng",
            "origin": "https://search.example/",
        },
    )
    result = await execute_public_web(settings, "web_search", {"query": "news"})
    assert result.get("status") == "error"
    assert result["error"]["code"] == "invalid_provider_response"


@pytest.mark.asyncio
async def test_redirect_to_insecure_scheme_is_rejected_before_second_connect(network):
    network.respond("", status="302 Found", Location="http://other.example/report")
    result = await execute_public_web(
        Settings(_env_file=None), "web_extract", {"url": "https://example.org/report"}
    )
    assert result.get("status") == "blocked"
    assert result["error"]["code"] == "unsafe_url"
    assert network.resolutions == ["example.org"]
    assert len(network.sockets) == 1


@pytest.mark.asyncio
async def test_public_ipv6_is_pinned_without_blocking_legitimate_pages(network):
    network.addresses["example.org"] = ["2606:4700:4700::1111"]
    network.respond("<p>Public IPv6 page</p>")
    result = await execute_public_web(
        Settings(_env_file=None), "web_extract", {"url": "https://example.org/report"}
    )
    assert result.get("status") == "ok"
    assert result["text"] == "Public IPv6 page"
    assert network.sockets[0].destination == ("2606:4700:4700::1111", 443, 0, 0)
    assert network.tls_hosts == ["example.org"]
