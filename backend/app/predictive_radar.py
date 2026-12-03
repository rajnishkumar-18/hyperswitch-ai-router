from collections import deque
from dataclasses import dataclass, field
from typing import Deque, Dict, Optional, Tuple

TIMEOUT_MICRO_CODES = {
    "504",
    "GATEWAY_TIMEOUT",
    "ISSUER_TIMEOUT",
    "ISSUER_SLOW",
    "U30",
    "Z9",
}


@dataclass
class RadarTrack:
    baseline_latency_ms: float = 200.0
    fast_latency_ms: float = 200.0
    samples: int = 0
    timeout_window: Deque[int] = field(default_factory=lambda: deque(maxlen=15))


class PredictiveFailureRadar:
    """
    Detects pre-failure latency creep, timeout micro-signals, and issuer maintenance
    windows BEFORE hard failures trip the reactive circuit breaker.
    """

    def __init__(
        self,
        alpha_fast: float = 0.30,
        alpha_baseline: float = 0.04,
        creep_trigger_ms: float = 50.0,
        critical_delta_ms: float = 350.0,
    ) -> None:
        self.alpha_fast = alpha_fast
        self.alpha_baseline = alpha_baseline
        self.creep_trigger_ms = creep_trigger_ms
        self.critical_delta_ms = critical_delta_ms

        self.gateway_tracks: Dict[str, RadarTrack] = {}
        self.rail_tracks: Dict[str, RadarTrack] = {}
        # issuer_bank -> (start_hour, end_hour, force_active)
        self.maintenance_windows: Dict[str, Tuple[int, int, bool]] = {}

    def _rail_key(self, gateway: str, payment_method: str, issuer_bank: str) -> str:
        return f"{gateway.lower()}:{payment_method.upper()}:{issuer_bank.upper()}"

    def register_gateway(self, gateway: str) -> None:
        gw = gateway.lower()
        if gw not in self.gateway_tracks:
            self.gateway_tracks[gw] = RadarTrack()

    def set_maintenance_window(
        self,
        issuer_bank: str,
        start_hour: int = 2,
        end_hour: int = 3,
        force_active: bool = False,
    ) -> None:
        self.maintenance_windows[issuer_bank.upper()] = (start_hour, end_hour, force_active)

    def clear_maintenance_windows(self) -> None:
        self.maintenance_windows.clear()

    def reset_signals(self) -> None:
        """Soft-resets latency creep tracks when chaos rules are cleared."""
        for gw in list(self.gateway_tracks.keys()):
            self.gateway_tracks[gw] = RadarTrack()
        self.rail_tracks.clear()
        self.maintenance_windows.clear()

    def _update_track(
        self,
        track: RadarTrack,
        latency_ms: float,
        is_success: bool,
        error_code: Optional[str],
    ) -> None:
        if track.samples == 0:
            track.fast_latency_ms = latency_ms
            track.baseline_latency_ms = min(latency_ms, 260.0)
        else:
            track.fast_latency_ms = (
                self.alpha_fast * latency_ms + (1.0 - self.alpha_fast) * track.fast_latency_ms
            )
            # Only let healthy latency shift the long-term baseline so slow outages never poison it
            if is_success and latency_ms <= track.baseline_latency_ms * 1.35:
                track.baseline_latency_ms = (
                    self.alpha_baseline * latency_ms
                    + (1.0 - self.alpha_baseline) * track.baseline_latency_ms
                )

        is_timeout_signal = (
            latency_ms >= 2200.0
            or (error_code is not None and error_code.upper() in TIMEOUT_MICRO_CODES)
        )
        track.timeout_window.append(1 if is_timeout_signal else 0)
        track.samples += 1

    def record_outcome(
        self,
        gateway: str,
        payment_method: str,
        issuer_bank: str,
        latency_ms: float,
        is_success: bool,
        error_code: Optional[str] = None,
    ) -> None:
        gw = gateway.lower()
        self.register_gateway(gw)
        self._update_track(self.gateway_tracks[gw], latency_ms, is_success, error_code)

        rkey = self._rail_key(gw, payment_method, issuer_bank)
        if rkey not in self.rail_tracks:
            self.rail_tracks[rkey] = RadarTrack()
        self._update_track(self.rail_tracks[rkey], latency_ms, is_success, error_code)

    def _score_track(self, track: RadarTrack) -> Tuple[float, float, float]:
        if track.samples == 0:
            return 0.0, 0.0, 0.0

        delta_ms = max(0.0, track.fast_latency_ms - track.baseline_latency_ms)
        if delta_ms <= self.creep_trigger_ms:
            latency_risk = 0.0
        else:
            latency_risk = min(
                1.0,
                (delta_ms - self.creep_trigger_ms) / max(1.0, self.critical_delta_ms),
            )

        timeout_rate = (
            sum(track.timeout_window) / len(track.timeout_window)
            if len(track.timeout_window) >= 3
            else 0.0
        )
        timeout_risk = min(1.0, timeout_rate * 2.5)

        combined = min(
            1.0,
            max(latency_risk, timeout_risk) + 0.20 * min(latency_risk, timeout_risk),
        )
        return combined, delta_ms, timeout_rate

    def _is_in_maintenance(self, issuer_bank: str, hour_of_day: int) -> bool:
        win = self.maintenance_windows.get(issuer_bank.upper())
        if not win:
            return False
        start_h, end_h, force_active = win
        if force_active:
            return True
        if start_h <= end_h:
            return start_h <= hour_of_day <= end_h
        return hour_of_day >= start_h or hour_of_day <= end_h

    def classify_status(self, risk: float) -> str:
        if risk >= 0.75:
            return "PRE_FAILURE_CRITICAL"
        if risk >= 0.50:
            return "DEGRADING"
        if risk >= 0.25:
            return "WATCH"
        return "HEALTHY"

    def get_risk(
        self,
        gateway: str,
        payment_method: str,
        issuer_bank: str,
        hour_of_day: int = 20,
    ) -> Tuple[float, str, str]:
        gw = gateway.lower()
        self.register_gateway(gw)

        gw_track = self.gateway_tracks[gw]
        gw_risk, gw_delta, gw_to = self._score_track(gw_track)

        rail_track = self.rail_tracks.get(self._rail_key(gw, payment_method, issuer_bank))
        rail_risk, rail_delta, rail_to = (
            self._score_track(rail_track) if rail_track and rail_track.samples >= 2 else (0.0, 0.0, 0.0)
        )

        # Blend gateway-wide stress with granular (gateway + method + issuer) isolation
        risk = max(gw_risk, rail_risk)
        reasons = []

        if rail_risk > gw_risk and rail_risk >= 0.25:
            reasons.append(f"{issuer_bank.upper()}-{payment_method.upper()} rail creep (+{rail_delta:.0f}ms)")
        elif gw_delta > self.creep_trigger_ms:
            reasons.append(f"EWMA latency +{gw_delta:.0f}ms vs baseline")

        if max(gw_to, rail_to) >= 0.15:
            reasons.append(f"timeout micro-spikes ({max(gw_to, rail_to) * 100:.0f}%)")

        if self._is_in_maintenance(issuer_bank, hour_of_day) and gw == f"{issuer_bank.lower()}_direct":
            risk = min(1.0, max(risk, 0.72))
            reasons.append(f"{issuer_bank.upper()} maintenance window active")

        status = self.classify_status(risk)
        reason_str = ", ".join(reasons) if reasons else "nominal latency & zero timeout creep"
        return round(risk, 4), status, reason_str

    def get_gateway_summary(self, gateway: str) -> Dict[str, object]:
        gw = gateway.lower()
        self.register_gateway(gw)
        track = self.gateway_tracks[gw]
        risk, delta_ms, timeout_rate = self._score_track(track)
        return {
            "pre_failure_risk": round(risk, 3),
            "radar_status": self.classify_status(risk),
            "ewma_latency_ms": round(track.fast_latency_ms, 1),
            "baseline_latency_ms": round(track.baseline_latency_ms, 1),
            "latency_creep_ms": round(delta_ms, 1),
            "timeout_signal_rate": round(timeout_rate, 3),
        }