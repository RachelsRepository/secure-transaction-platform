"""HTTP metrics and correlation middleware."""

from __future__ import annotations

import time
import uuid

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response

from stip.presentation.metrics import REQUEST_LATENCY, REQUESTS


class ObservabilityMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        correlation_id = request.headers.get("x-request-id") or str(uuid.uuid4())
        request.state.correlation_id = correlation_id
        started = time.perf_counter()
        response = await call_next(request)
        elapsed = time.perf_counter() - started
        path = request.url.path
        # Avoid high-cardinality path labels for dynamic IDs
        label_path = path if path.count("/") <= 3 else "/".join(path.split("/")[:3]) + "/*"
        REQUESTS.labels(
            method=request.method,
            path=label_path,
            status=str(response.status_code),
        ).inc()
        REQUEST_LATENCY.labels(method=request.method, path=label_path).observe(elapsed)
        response.headers["X-Request-Id"] = correlation_id
        return response
