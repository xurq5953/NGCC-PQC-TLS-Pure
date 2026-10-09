"""Direct-loopback HTTP checks for the isolated framework bootstrap.

The helper uses http.client so environment proxy settings cannot redirect local
health, authentication, or Vite probes to an external service.
"""

from __future__ import annotations

import json
import sys
from http.client import HTTPConnection
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit


def request(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    body: bytes | None = None,
) -> tuple[int, dict[str, str], bytes]:
    """Send one request directly to a loopback HTTP endpoint."""
    parsed = urlsplit(url)
    if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost"}:
        raise ValueError("HTTP probes are restricted to loopback URLs")
    port = parsed.port or 80
    path = parsed.path or "/"
    if parsed.query:
        path = f"{path}?{parsed.query}"
    connection = HTTPConnection(parsed.hostname, port, timeout=8)
    try:
        connection.request(method, path, body=body, headers=headers or {})
        response = connection.getresponse()
        return response.status, {key.lower(): value for key, value in response.getheaders()}, response.read()
    finally:
        connection.close()


def require(condition: bool, message: str) -> None:
    """Raise a terse self-test error without echoing response bodies."""
    if not condition:
        raise RuntimeError(message)


def json_object(body: bytes, label: str) -> dict[str, Any]:
    """Parse a JSON response and require an object."""
    value = json.loads(body)
    require(isinstance(value, dict), f"{label} response was not a JSON object")
    return value


def javascript_response(status: int, headers: dict[str, str], body: bytes, label: str) -> None:
    """Validate a successful, transformed JavaScript module response."""
    mime = headers.get("content-type", "").split(";", 1)[0].strip().lower()
    require(status == 200, f"{label} returned HTTP {status}")
    require(mime in {"text/javascript", "application/javascript"}, f"{label} returned unexpected MIME {mime!r}")
    require(bool(body), f"{label} response was empty")


def fetch(url: str, destination: Path, marker: str) -> None:
    """Fetch a single loopback page for startup readiness."""
    status, _, body = request(url)
    require(status == 200, f"startup probe returned HTTP {status}")
    require(marker.encode() in body, "startup response lacked its expected application marker")
    destination.write_bytes(body)
    destination.chmod(0o600)


def selftest() -> int:
    """Exercise real backend auth APIs and Vite-transformed modules."""
    assertions = 0

    status, _, body = request("http://127.0.0.1:19999/health")
    health = json_object(body, "health")
    require(status == 200 and health.get("status") == "ok", "backend health check failed")
    assertions += 1

    status, _, body = request("http://127.0.0.1:19999/api/v1/route/user-routes")
    if status == 200:
        unauthenticated = json_object(body, "unauthenticated API")
        require(str(unauthenticated.get("code")) in {"2100", "2101"}, "unauthenticated API returned HTTP 200 without an auth rejection code")
    else:
        require(status in {401, 403}, f"unauthenticated API returned unexpected HTTP {status}")
    assertions += 1

    login_body = json.dumps({"user_name": "Soybean", "password": "123456"}).encode()
    status, _, body = request(
        "http://127.0.0.1:19999/api/v1/auth/login",
        method="POST",
        headers={"Content-Type": "application/json"},
        body=login_body,
    )
    login = json_object(body, "login")
    require(status == 200 and str(login.get("code")) == "0000", "seeded login failed")
    data = login.get("data")
    require(isinstance(data, dict), "login response omitted its data object")
    token = data.get("token")
    require(isinstance(token, str) and token, "login response omitted its token")
    assertions += 1

    status, _, body = request(
        "http://127.0.0.1:19999/api/v1/route/user-routes",
        headers={"Authorization": f"Bearer {token}"},
    )
    routes_response = json_object(body, "authenticated routes")
    routes_data = routes_response.get("data")
    require(status == 200 and str(routes_response.get("code")) == "0000", "authenticated route API failed")
    require(isinstance(routes_data, dict), "authenticated route API omitted its data object")
    routes = routes_data.get("routes")
    require(isinstance(routes, list) and len(routes) > 0, "authenticated route API returned no routes")
    assertions += 1

    status, _, body = request("http://127.0.0.1:19527/login")
    require(status == 200 and b'<div id="app">' in body and b"src/main.ts" in body, "frontend login shell was not served")
    assertions += 1

    status, headers, body = request("http://127.0.0.1:19527/src/main.ts")
    javascript_response(status, headers, body, "compiled Vite main module")
    require(b"createApp" in body or b"createSSRApp" in body, "compiled Vite main module lacked Vue bootstrap code")
    require(b".mount(" in body, "compiled Vite main module lacked an application mount")
    assertions += 1

    status, headers, body = request("http://127.0.0.1:19527/@vite/client")
    javascript_response(status, headers, body, "Vite client module")
    require(b"createHotContext" in body or b"updateStyle" in body, "Vite client response lacked compiled client code")
    assertions += 1

    return assertions


def main(argv: list[str]) -> int:
    """Run startup fetch or the complete self-test."""
    if len(argv) == 4 and argv[0] == "fetch":
        fetch(argv[1], Path(argv[2]), argv[3])
        return 0
    if argv == ["selftest"]:
        print(selftest())
        return 0
    print("usage: http_probe.py fetch URL OUTPUT MARKER | selftest", file=sys.stderr)
    return 2


if __name__ == "__main__":
    try:
        raise SystemExit(main(sys.argv[1:]))
    except Exception as exc:
        print(f"loopback HTTP probe failed: {exc}", file=sys.stderr)
        raise SystemExit(1) from None
