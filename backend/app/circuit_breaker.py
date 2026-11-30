import time
from collections import deque
from typing import Deque, Dict, Optional, Tuple

CRITICAL_ERRORS = {"U30", "Z9", "ISSUER_DOWN", "GATEWAY_TIMEOUT"}


class GatewayCircuitBreaker:
    def __init__(
        self,
        window_seconds: int = 30,
        failure_threshold: float = 0.35,
        latency_threshold_ms: float = 3000.0,
        min_samples: int = 5,
        cooldown_seconds: int = 20,
    ) -> None:
        self.window_seconds = window_seconds
        self.failure_threshold = failure_threshold
        self.latency_threshold_ms = latency_threshold_ms
        self.min_samples = min_samples
        self.cooldown_seconds = cooldown_seconds

        self.windows: Dict[str, Deque[Tuple[float, bool, float, Optional[str]]]] = {}
        self.states: Dict[str, str] = {}
        self.opened_at: Dict[str, float] = {}
        self.canary_successes: Dict[str, int] = {}
        self.chaos_rules: Dict[str, Dict[str, float]] = {}

    def register_gateway(self, gateway: str) -> None:
        self.windows.setdefault(gateway, deque())
        self.states.setdefault(gateway, "CLOSED")
        self.canary_successes.setdefault(gateway, 0)

    def _prune(self, gateway: str, now: float) -> None:
        dq = self.windows.setdefault(gateway, deque())
        cutoff = now - self.window_seconds
        while dq and dq[0][0] < cutoff:
            dq.popleft()

    def record_outcome(
        self, gateway: str, is_success: bool, latency_ms: float, error_code: Optional[str] = None
    ) -> None:
        now = time.time()
        self.register_gateway(gateway)
        self._prune(gateway, now)
        self.windows[gateway].append((now, is_success, latency_ms, error_code))

        state = self.states[gateway]
        if state == "HALF_OPEN":
            if is_success and latency_ms < self.latency_threshold_ms:
                self.canary_successes[gateway] += 1
                if self.canary_successes[gateway] >= 8:
                    self.states[gateway] = "CLOSED"
                    self.canary_successes[gateway] = 0
            else:
                self.states[gateway] = "OPEN"
                self.opened_at[gateway] = now
                self.canary_successes[gateway] = 0
            return

        dq = self.windows[gateway]
        if len(dq) >= self.min_samples:
            failures = sum(1 for _, ok, _, err in dq if (not ok) or (err in CRITICAL_ERRORS))
            fail_rate = failures / len(dq)
            avg_lat = sum(lat for _, _, lat, _ in dq) / len(dq)

            if fail_rate >= self.failure_threshold or avg_lat >= self.latency_threshold_ms:
                self.states[gateway] = "OPEN"
                self.opened_at[gateway] = now
                self.canary_successes[gateway] = 0

    def get_state(self, gateway: str) -> str:
        self.register_gateway(gateway)
        now = time.time()
        if self.states[gateway] == "OPEN":
            if now - self.opened_at.get(gateway, 0.0) >= self.cooldown_seconds:
                self.states[gateway] = "HALF_OPEN"
                self.canary_successes[gateway] = 0
        return self.states[gateway]

    def canary_traffic_ratio(self, gateway: str) -> float:
        if self.get_state(gateway) != "HALF_OPEN":
            return 0.0
        return 0.20 if self.canary_successes.get(gateway, 0) >= 3 else 0.05

    def get_health_summary(self, gateway: str) -> Dict[str, float | str | int]:
        now = time.time()
        self._prune(gateway, now)
        dq = self.windows.get(gateway, deque())
        total = len(dq)
        sr = (sum(1 for _, ok, _, _ in dq if ok) / total) if total else 1.0
        avg_lat = (sum(lat for _, _, lat, _ in dq) / total) if total else 180.0
        return {
            "state": self.get_state(gateway),
            "window_txns_30s": total,
            "window_sr_30s": round(sr, 4),
            "window_avg_latency_ms": round(avg_lat, 1),
            "canary_successes": self.canary_successes.get(gateway, 0),
        }