from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from app.db.base import utc_now


@dataclass
class SimulatedFaultRecord:
    failure_type: str
    component: str
    error_count: int
    latency_ms: float
    injected_at: datetime = field(default_factory=utc_now)
    cleared: bool = False


class RuntimeMetricsCollector:
    """In-process rolling metrics collector for HTTP telemetry & local SRE failure simulation."""

    def __init__(self, window_size: int = 500) -> None:
        self._latencies_ms: deque[float] = deque(maxlen=window_size)
        self._status_codes: deque[int] = deque(maxlen=window_size)
        self._total_requests: int = 0
        self._total_5xx: int = 0
        self._llm_failures: int = 0
        self._llm_fallbacks: int = 0
        self._adapter_timeouts: int = 0
        self._simulated_faults: list[SimulatedFaultRecord] = []

    def record_http(self, *, status_code: int, duration_ms: float) -> None:
        self._total_requests += 1
        self._status_codes.append(status_code)
        self._latencies_ms.append(duration_ms)
        if status_code >= 500:
            self._total_5xx += 1

    def record_llm_fallback(self, *, failed: bool = False) -> None:
        self._llm_fallbacks += 1
        if failed:
            self._llm_failures += 1

    def record_adapter_timeout(self) -> None:
        self._adapter_timeouts += 1

    def inject_simulated_fault(
        self,
        *,
        failure_type: str,
        component: str,
        error_count: int,
        latency_ms: float,
    ) -> SimulatedFaultRecord:
        fault = SimulatedFaultRecord(
            failure_type=failure_type,
            component=component,
            error_count=error_count,
            latency_ms=latency_ms,
        )
        self._simulated_faults.append(fault)
        if failure_type == "HTTP_5XX_SPIKE":
            for _ in range(error_count):
                self.record_http(status_code=503, duration_ms=latency_ms)
        elif failure_type == "LLM_PROVIDER_FAILURE":
            self._llm_failures += error_count
            self._llm_fallbacks += error_count
        elif failure_type == "ADAPTER_TIMEOUT":
            self._adapter_timeouts += error_count
        return fault

    def active_simulated_faults(self) -> list[SimulatedFaultRecord]:
        return [f for f in self._simulated_faults if not f.cleared]

    def clear_simulated_faults(self, component: str | None = None) -> int:
        cleared = 0
        for f in self._simulated_faults:
            if not f.cleared and (component is None or f.component == component):
                f.cleared = True
                cleared += 1
        return cleared

    def snapshot(self) -> dict[str, Any]:
        latencies = sorted(self._latencies_ms)
        p95 = latencies[int(len(latencies) * 0.95)] if latencies else 0.0
        avg = round(sum(latencies) / len(latencies), 2) if latencies else 0.0
        recent_5xx = sum(1 for c in self._status_codes if c >= 500)
        window_n = len(self._status_codes)
        err_rate = round((recent_5xx / window_n) * 100, 2) if window_n else 0.0
        return {
            "total_requests": self._total_requests,
            "window_requests": window_n,
            "window_5xx_count": recent_5xx,
            "window_5xx_rate_pct": err_rate,
            "avg_latency_ms": avg,
            "p95_latency_ms": round(p95, 2),
            "llm_failures": self._llm_failures,
            "llm_fallbacks": self._llm_fallbacks,
            "adapter_timeouts": self._adapter_timeouts,
            "active_simulated_faults": [
                {
                    "failure_type": f.failure_type,
                    "component": f.component,
                    "error_count": f.error_count,
                    "latency_ms": f.latency_ms,
                    "injected_at": f.injected_at.isoformat(),
                }
                for f in self.active_simulated_faults()
            ],
        }


_GLOBAL_METRICS = RuntimeMetricsCollector()


def get_runtime_metrics() -> RuntimeMetricsCollector:
    return _GLOBAL_METRICS
