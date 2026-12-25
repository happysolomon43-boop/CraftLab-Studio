"""Gated, redirect-blocking, idempotent HTTP client for optional model endpoints.

Layer-0 module: standard library only. Zero domain imports.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from .io import ExternalAccessError, ResourceLimitError, SchemaError, canonical_sha256, parse_json_strict

_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
        raise ExternalAccessError(
            f"HTTP redirect ({code}) rejected for model endpoint",
            details={"status": code, "newurl": newurl},
        )


def _validate_endpoint(endpoint: str, *, allow_egress: bool) -> urllib.parse.ParseResult:
    if not isinstance(endpoint, str) or not endpoint.strip():
        raise ExternalAccessError("Model endpoint must be a nonempty URL")
    parsed = urllib.parse.urlparse(endpoint)
    host = (parsed.hostname or "").lower()
    is_loopback = host in _LOOPBACK_HOSTS
    if parsed.scheme == "http" and not is_loopback:
        raise ExternalAccessError(
            f"Plaintext HTTP forbidden for non-loopback endpoint: {endpoint!r}"
        )
    if parsed.scheme not in ("https", "http") or not host:
        raise ExternalAccessError(
            f"Use HTTPS or an explicit loopback HTTP endpoint: {endpoint!r}"
        )
    if parsed.username or parsed.password or parsed.fragment:
        raise ExternalAccessError("Endpoint must not contain credentials or URL fragments")
    egress_enabled = allow_egress or os.environ.get("STUDIO_ALLOW_EGRESS") == "1"
    if not is_loopback and not egress_enabled:
        raise ExternalAccessError(
            f"External egress blocked for {host!r}; pass allow_egress=True or set STUDIO_ALLOW_EGRESS=1",
            details={"host": host},
        )
    return parsed


def request_model(
    endpoint: str,
    model: str,
    key_env: str | None,
    messages: list[dict[str, Any]],
    *,
    timeout: float = 120.0,
    idempotency_key: str | None = None,
    allow_egress: bool = False,
    max_bytes: int = 4_000_000,
) -> dict[str, Any]:
    """POST a chat-completion request with strict scheme, redirect, egress, and size checks."""
    _validate_endpoint(endpoint, allow_egress=allow_egress)
    if not isinstance(model, str) or not model.strip():
        raise SchemaError("Model identifier must be nonempty")
    if max_bytes <= 0:
        raise SchemaError("max_bytes must be positive")

    idem = idempotency_key or canonical_sha256(
        {"endpoint": endpoint, "model": model, "messages": messages}
    )
    headers = {
        "Content-Type": "application/json",
        "Idempotency-Key": str(idem),
    }
    if key_env:
        token = os.environ.get(key_env)
        if not token:
            raise ExternalAccessError(
                f"Configured model key environment variable {key_env!r} is absent"
            )
        headers["Authorization"] = f"Bearer {token}"

    body = json.dumps(
        {"model": model, "messages": messages, "temperature": 0.2},
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    req = urllib.request.Request(endpoint, data=body, headers=headers, method="POST")
    opener = urllib.request.build_opener(_NoRedirect())
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read(max_bytes + 1)
    except ExternalAccessError:
        raise
    except urllib.error.HTTPError as exc:
        if 300 <= exc.code < 400:
            raise ExternalAccessError(
                f"HTTP redirect ({exc.code}) rejected for model endpoint",
                details={"status": exc.code},
            ) from exc
        raise ExternalAccessError(
            f"Model endpoint HTTP error {exc.code}: {exc.reason}",
            details={"status": exc.code},
        ) from exc

    if len(raw) > max_bytes:
        raise ResourceLimitError(
            f"Model response exceeds max_bytes ({len(raw)} > {max_bytes})",
            details={"size_bytes": len(raw), "max_bytes": max_bytes},
        )
    envelope = parse_json_strict(raw, label="model response envelope")
    try:
        content = envelope["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise SchemaError(f"Malformed model response envelope: {exc}") from exc
    if not isinstance(content, str):
        raise SchemaError("Model response content must be a JSON string")
    result = parse_json_strict(content, label="model response content")
    if not isinstance(result, dict):
        raise SchemaError("Model response JSON content must be an object")
    return result
