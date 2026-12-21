"""Zero-dependency Prometheus metrics collector and text-format exporter."""
from __future__ import annotations

import threading
import time
from collections import defaultdict

from fastapi import Request
from fastapi.responses import PlainTextResponse


def _normalize_path(path: str) -> str:
    """Collapse dynamic path segments to avoid unbounded Prometheus label cardinality."""
    parts = [p for p in path.split("/") if p]
    if not parts:
        return "/"
    out = []
    for idx, p in enumerate(parts):
        if idx == 0 and p in {"v1", "v2"}:
            out.append(p)
        elif any(c.isdigit() for c in p) or len(p) > 24:
            out.append(":id")
        else:
            out.append(p)
    return "/" + "/".join(out)


class MetricsRegistry:
    """Thread-safe counters and duration sums exported in Prometheus 0.0.4 format."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._req_total: dict[tuple[str, str, int], int] = defaultdict(int)
        self._req_duration_sum: dict[tuple[str, str], float] = defaultdict(float)
        self._req_duration_count: dict[tuple[str, str], int] = defaultdict(int)

    def observe_request(self, method: str, path: str, status_code: int, duration_seconds: float) -> None:
        norm = _normalize_path(path)
        m = method.upper()
        with self._lock:
            self._req_total[(m, norm, int(status_code))] += 1
            self._req_duration_sum[(m, norm)] += max(0.0, float(duration_seconds))
            self._req_duration_count[(m, norm)] += 1

    def render_prometheus(self) -> str:
        lines = [
            "# HELP complyr_http_requests_total Total HTTP requests handled by Complyr.",
            "# TYPE complyr_http_requests_total counter",
        ]
        with self._lock:
            for (method, path, status), count in sorted(self._req_total.items()):
                lines.append(
                    f'complyr_http_requests_total{{method="{method}",path="{path}",status="{status}"}} {count}'
                )
            lines.append("# HELP complyr_http_request_duration_seconds HTTP request latency sum and count.")
            lines.append("# TYPE complyr_http_request_duration_seconds summary")
            for (method, path), total in sorted(self._req_duration_sum.items()):
                cnt = self._req_duration_count[(method, path)]
                lines.append(f'complyr_http_request_duration_seconds_sum{{method="{method}",path="{path}"}} {total:.6f}')
                lines.append(f'complyr_http_request_duration_seconds_count{{method="{method}",path="{path}"}} {cnt}')
        return "\n".join(lines) + "\n"


REGISTRY = MetricsRegistry()


async def metrics_middleware(request: Request, call_next):
    start = time.perf_counter()
    response = await call_next(request)
    elapsed = time.perf_counter() - start
    if request.url.path != "/metrics":
        REGISTRY.observe_request(request.method, request.url.path, response.status_code, elapsed)
    return response


def metrics_response() -> PlainTextResponse:
    return PlainTextResponse(
        content=REGISTRY.render_prometheus(),
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )
