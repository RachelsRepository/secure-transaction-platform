"""Deterministic Compose/API recovery wait helpers.

Uses short bounded polling with fresh TCP connections (no keep-alive reuse)
so waits survive ``docker compose restart api`` without stale-socket flakes.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from typing import Any

import httpx

BASE_URL = os.environ.get("STIP_E2E_BASE_URL", "http://127.0.0.1:8000")
PROVIDER_URL = os.environ.get("STIP_E2E_PROVIDER_URL", "http://127.0.0.1:8090")
COMPOSE = os.environ.get("STIP_COMPOSE_CMD", "docker compose").split()
REPO_ROOT = os.environ.get(
    "STIP_REPO_ROOT",
    os.path.abspath(os.path.join(os.path.dirname(__file__), "../..")),
)

# Disable keep-alive so restart tests never reuse sockets to a dead process.
NO_KEEPALIVE = httpx.Limits(max_keepalive_connections=0, max_connections=40)


def compose(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603
        [*COMPOSE, *args],
        check=False,
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
    )


def fresh_client(*, base_url: str = BASE_URL, timeout: float = 10.0) -> httpx.Client:
    return httpx.Client(base_url=base_url, timeout=timeout, limits=NO_KEEPALIVE)


def invalidate_client(client: httpx.Client) -> None:
    """Drop pooled connections after a process restart (best-effort)."""
    try:
        client.close()
    except OSError:
        return


def wait_http(
    path: str,
    *,
    base_url: str = BASE_URL,
    expect: int = 200,
    timeout: float = 60.0,
    interval: float = 0.5,
    request_timeout: float = 3.0,
) -> httpx.Response:
    """Poll until HTTP status matches ``expect``; tolerate transport errors."""
    deadline = time.time() + timeout
    last_exc: Exception | None = None
    last_status: int | None = None
    while time.time() < deadline:
        try:
            with fresh_client(base_url=base_url, timeout=request_timeout) as client:
                response = client.get(path)
            last_status = response.status_code
            if response.status_code == expect:
                return response
        except (httpx.TransportError, httpx.TimeoutException) as exc:
            last_exc = exc
        time.sleep(interval)
    raise AssertionError(
        f"timeout waiting for {base_url}{path} status={expect} "
        f"last_status={last_status} last_error={last_exc}"
    )


def wait_live(*, timeout: float = 60.0, interval: float = 0.5) -> httpx.Response:
    return wait_http("/health/live", expect=200, timeout=timeout, interval=interval)


def wait_ready(
    *,
    timeout: float = 90.0,
    interval: float = 0.5,
    required: tuple[str, ...] = ("database", "redis", "kafka"),
) -> dict[str, Any]:
    """Poll readiness until HTTP 200 and every required component is ``up``."""
    deadline = time.time() + timeout
    last_exc: Exception | None = None
    last_status: int | None = None
    last_body: str | None = None
    while time.time() < deadline:
        try:
            with fresh_client(timeout=3.0) as client:
                response = client.get("/health/ready")
            last_status = response.status_code
            last_body = response.text
            # During recovery: connection may succeed with 503 — keep polling.
            if response.status_code == 200:
                payload = response.json()
                checks = payload.get("checks") or {}
                if payload.get("status") == "ok" and all(
                    (checks.get(name) or {}).get("status") == "up" for name in required
                ):
                    return payload
        except (httpx.TransportError, httpx.TimeoutException) as exc:
            last_exc = exc
        time.sleep(interval)

    diagnostics = _restart_diagnostics()
    raise AssertionError(
        "timeout waiting for /health/ready with all dependencies up\n"
        f"last_status={last_status}\nlast_body={last_body}\nlast_error={last_exc}\n"
        f"{diagnostics}"
    )


def wait_api_recovered(
    *,
    live_timeout: float = 60.0,
    ready_timeout: float = 90.0,
    interval: float = 0.5,
) -> dict[str, Any]:
    """After API restart: container running → liveness → full readiness."""
    _wait_service_running("api", timeout=live_timeout, interval=interval)
    wait_live(timeout=live_timeout, interval=interval)
    return wait_ready(timeout=ready_timeout, interval=interval)


def _wait_service_running(
    service: str,
    *,
    timeout: float,
    interval: float,
) -> None:
    deadline = time.time() + timeout
    last = ""
    while time.time() < deadline:
        result = compose("ps", "--format", "json", service)
        last = (result.stdout or "") + (result.stderr or "")
        # Compose v2 may emit a JSON object or NDJSON lines.
        running = False
        for line in (result.stdout or "").strip().splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            state = str(row.get("State") or row.get("Status") or "").lower()
            if "running" in state:
                running = True
                break
        if not running and "running" in last.lower() and "exit" not in last.lower():
            # Fallback text mode
            running = "Up" in last
        if running:
            return
        time.sleep(interval)
    raise AssertionError(
        f"timeout waiting for compose service {service} to be running\n{last}\n"
        f"{_restart_diagnostics()}"
    )


def _restart_diagnostics() -> str:
    ps = compose("ps")
    logs = compose("logs", "api", "--no-color", "--tail", "100")
    return (
        f"--- compose ps ---\n{ps.stdout}\n{ps.stderr}\n"
        f"--- api logs (tail) ---\n{logs.stdout}\n{logs.stderr}"
    )
