import random
from typing import Dict, List, Optional, Tuple

import numpy as np

from .circuit_breaker import GatewayCircuitBreaker
from .copilot_agent import PolicyStore
from .db import StateStore
from .onnx_scorer import OnnxSuccessScorer
from .predictive_radar import PredictiveFailureRadar
from .schemas import PaymentContext


class AdaptiveBanditRouter:
    def __init__(
        self,
        state_store: StateStore,
        circuit_breaker: GatewayCircuitBreaker,
        onnx_scorer: OnnxSuccessScorer,
        predictive_radar: Optional[PredictiveFailureRadar] = None,
        policy_store: Optional[PolicyStore] = None,
        alpha: float = 0.35,
        ts_scale: float = 0.25,
        cost_weight: float = 2.5,
        risk_weight: float = 0.90,
        high_value_threshold: float = 5000.0,
        cold_start_min_txns: int = 50,
        cold_start_cap: float = 0.05,
        policy_mode: str = "THOMPSON_SAMPLING",
    ) -> None:
        self.store = state_store
        self.cb = circuit_breaker
        self.onnx = onnx_scorer
        self.radar = predictive_radar or PredictiveFailureRadar()
        self.policy_store = policy_store or PolicyStore()
        self.alpha = alpha
        self.ts_scale = ts_scale
        self.cost_weight = cost_weight
        self.risk_weight = risk_weight
        self.high_value_threshold = high_value_threshold
        self.cold_start_min_txns = cold_start_min_txns
        self.cold_start_cap = cold_start_cap
        self.policy_mode = policy_mode

        self.mdr_rates: Dict[str, float] = {
            "razorpay": 0.0200,
            "payu": 0.0185,
            "cashfree": 0.0175,
            "hdfc_direct": 0.0120,
        }

        self.dim = 7
        self.A: Dict[str, np.ndarray] = {}
        self.b: Dict[str, np.ndarray] = {}

        # Hierarchical fallback tables for unseen Card BINs
        self.bin_stats: Dict[str, List[float]] = {}
        self.bank_net_stats: Dict[str, List[float]] = {}
        self.method_stats: Dict[str, List[float]] = {
            "UPI": [94.0, 100.0],
            "CARD": [90.0, 100.0],
            "NETBANKING": [87.0, 100.0],
        }

        for gw in self.mdr_rates:
            self._init_gateway_matrices(gw)

    def _init_gateway_matrices(self, gw: str) -> None:
        self.A[gw] = np.identity(self.dim, dtype=np.float64)
        self.b[gw] = np.zeros((self.dim, 1), dtype=np.float64)
        self.cb.register_gateway(gw)
        self.store.register_gateway(gw)
        self.radar.register_gateway(gw)

    def register_new_gateway(self, gateway_name: str, mdr_rate: float) -> None:
        gw = gateway_name.lower().strip()
        self.mdr_rates[gw] = mdr_rate
        if gw not in self.A:
            self._init_gateway_matrices(gw)

    def set_policy_mode(self, mode: str) -> None:
        if mode in ("LINUCB", "THOMPSON_SAMPLING"):
            self.policy_mode = mode

    def _hierarchical_bin_prior(self, ctx: PaymentContext) -> float:
        if ctx.card_bin and ctx.card_bin in self.bin_stats:
            succ, tot = self.bin_stats[ctx.card_bin]
            if tot >= 10:
                return succ / tot

        bank_net_key = f"{ctx.issuer_bank.upper()}_{ctx.card_network or ctx.payment_method}"
        if bank_net_key in self.bank_net_stats:
            succ, tot = self.bank_net_stats[bank_net_key]
            if tot >= 5:
                return succ / tot

        succ, tot = self.method_stats.get(ctx.payment_method, [90.0, 100.0])
        return succ / tot

    def _featurize(self, ctx: PaymentContext) -> np.ndarray:
        is_upi = 1.0 if ctx.payment_method == "UPI" else 0.0
        is_card = 1.0 if ctx.payment_method == "CARD" else 0.0
        amount_scaled = min(np.log1p(ctx.amount) / 12.0, 1.0)
        is_peak_hour = 1.0 if (19 <= ctx.hour_of_day <= 22) else 0.0
        is_hdfc = 1.0 if ctx.issuer_bank.upper() == "HDFC" else 0.0
        bin_prior = self._hierarchical_bin_prior(ctx)
        return np.array(
            [[1.0], [is_upi], [is_card], [amount_scaled], [is_peak_hour], [is_hdfc], [bin_prior]],
            dtype=np.float64,
        )

    def compute_reward(
        self,
        is_success: bool,
        gateway: str,
        gateway_latency_ms: float = 200.0,
    ) -> float:
        mdr = self.mdr_rates.get(gateway, 0.02)
        latency_penalty = min(0.25, max(0.0, (gateway_latency_ms - 300.0) / 3000.0) * 0.25)
        return (1.0 if is_success else 0.0) - (self.cost_weight * mdr) - latency_penalty

    def _score_bandit(self, gw: str, x: np.ndarray, active_policy: str) -> float:
        A_inv = np.linalg.inv(self.A[gw])
        theta = A_inv @ self.b[gw]

        if active_policy == "THOMPSON_SAMPLING":
            theta_mean = theta.ravel()
            cov = 0.5 * (A_inv + A_inv.T) * (self.ts_scale ** 2)
            cov += np.identity(self.dim, dtype=np.float64) * 1e-6
            try:
                theta_sample = np.random.multivariate_normal(theta_mean, cov)
                return float(np.dot(theta_sample, x.ravel()))
            except np.linalg.LinAlgError:
                return float(np.dot(theta_mean, x.ravel()))

        exploit = float((theta.T @ x).item())
        explore = self.alpha * float(np.sqrt(max(0.0, (x.T @ A_inv @ x).item())))
        return exploit + explore

    def select_gateway(
        self, ctx: PaymentContext
    ) -> Tuple[str, List[str], str, float, float, str]:
        x = self._featurize(ctx)
        all_gateways = list(self.mdr_rates.keys())
        active_policy = (
            self.policy_mode if ctx.routing_policy == "AUTO" else ctx.routing_policy
        )

        healthy = [gw for gw in all_gateways if self.cb.get_state(gw) == "CLOSED"]
        half_open = [gw for gw in all_gateways if self.cb.get_state(gw) == "HALF_OPEN"]

        # 1. Canary recovery probe for HALF_OPEN gateways
        for gw in half_open:
            if random.random() < self.cb.canary_traffic_ratio(gw):
                fallbacks = [g for g in healthy if g != gw]
                risk, _, _ = self.radar.get_risk(gw, ctx.payment_method, ctx.issuer_bank, ctx.hour_of_day)
                return (
                    gw,
                    fallbacks,
                    "CANARY_RECOVERY_PROBE",
                    self.onnx.predict_sr(ctx, gw),
                    risk,
                    f"Canary recovery probe on HALF_OPEN {gw} to verify bank restoration.",
                )

        # 2. Fail-open safety if every gateway is OPEN
        if not healthy:
            ranked = sorted(all_gateways, key=lambda g: self.mdr_rates[g])
            chosen = ranked[0]
            risk, _, _ = self.radar.get_risk(chosen, ctx.payment_method, ctx.issuer_bank, ctx.hour_of_day)
            return (
                chosen,
                ranked[1:],
                "FAIL_OPEN_STATIC",
                0.50,
                risk,
                f"All circuit breakers OPEN; fail-open fallback to lowest-MDR {chosen}.",
            )

        # Evaluate pre-failure radar risk across all healthy gateways
        risks: Dict[str, float] = {}
        risk_reasons: Dict[str, str] = {}
        for gw in healthy:
            r, _, r_msg = self.radar.get_risk(gw, ctx.payment_method, ctx.issuer_bank, ctx.hour_of_day)
            risks[gw] = r
            risk_reasons[gw] = r_msg

        degrading_gws = [gw for gw in healthy if risks[gw] >= 0.50]
        stable_gws = [gw for gw in healthy if risks[gw] < 0.50]

        # 3. 5% Low-Value Recovery Probe for DEGRADING gateways
        if degrading_gws and stable_gws and ctx.amount < 1000.0 and random.random() < 0.05:
            probe_gw = min(degrading_gws, key=lambda g: risks[g])
            return (
                probe_gw,
                stable_gws,
                "CANARY_RECOVERY_PROBE",
                self.onnx.predict_sr(ctx, probe_gw),
                risks[probe_gw],
                f"5% low-value latency probe on degrading {probe_gw} (risk={risks[probe_gw]:.2f}).",
            )

        # 4. 5% Capped Thompson Sampling for cold-start gateways (under 50 txns)
        cold_gateways = [
            gw for gw in stable_gws
            if self.store.get_cached_stats(gw)["total_txns"] < self.cold_start_min_txns
        ]
        warm_gateways = [gw for gw in healthy if gw not in cold_gateways]

        if cold_gateways and (not warm_gateways or random.random() < self.cold_start_cap):
            ts_scores = {}
            for gw in cold_gateways:
                stats = self.store.get_cached_stats(gw)
                succ = stats["success_txns"]
                fail = max(0.0, stats["total_txns"] - succ)
                sample = random.betavariate(2.0 + succ, 1.0 + fail)
                ts_scores[gw] = (
                    sample
                    - (self.cost_weight * self.mdr_rates[gw])
                    - (self.risk_weight * risks[gw])
                )

            ranked_cold = sorted(ts_scores, key=ts_scores.get, reverse=True)
            chosen = ranked_cold[0]
            fallbacks = [g for g in (warm_gateways + ranked_cold[1:]) if g != chosen]
            return (
                chosen,
                fallbacks,
                "COLD_START_THOMPSON_5PCT",
                self.onnx.predict_sr(ctx, chosen),
                risks[chosen],
                f"Cold-start 5% exploration cap selected {chosen} (MDR {self.mdr_rates[chosen]*100:.2f}%).",
            )

        # 5. High-Value GMV Shield
        gmv_shielded = False
        if ctx.amount >= self.high_value_threshold and degrading_gws and stable_gws:
            candidates = [gw for gw in warm_gateways if gw in stable_gws] or stable_gws
            gmv_shielded = True
        else:
            candidates = warm_gateways if warm_gateways else healthy

        # 6. Sub-0.1ms Merchant Co-Pilot Policy Guardrails
        candidates, preferred_gws, policy_notes = self.policy_store.evaluate(
            ctx, candidates, self.mdr_rates
        )

        # 7. Contextual Bandit (Thompson Sampling or LinUCB) + ONNX Prior + MDR + Predictive Risk
        scores: Dict[str, float] = {}
        raw_scores_no_risk: Dict[str, float] = {}
        sr_preds: Dict[str, float] = {}

        for gw in candidates:
            bandit_val = self._score_bandit(gw, x, active_policy)
            onnx_sr = self.onnx.predict_sr(ctx, gw)
            mdr_penalty = self.cost_weight * self.mdr_rates[gw]
            risk_penalty = self.risk_weight * risks[gw]
            policy_boost = 0.35 if gw in preferred_gws else 0.0

            sr_preds[gw] = onnx_sr
            raw_scores_no_risk[gw] = bandit_val + (0.20 * onnx_sr) - mdr_penalty + policy_boost
            scores[gw] = raw_scores_no_risk[gw] - risk_penalty

        ranked = sorted(candidates, key=scores.get, reverse=True)
        chosen = ranked[0]
        fallbacks = [
            g for g in ranked[1:] + [d for d in healthy if d not in ranked] if g != chosen
        ]

        unpenalized_winner = max(raw_scores_no_risk, key=raw_scores_no_risk.get)
        if policy_notes:
            strategy = "POLICY_GUARDRAIL_OPTIMIZED"
            reason = (
                f"Co-Pilot Policy active ({'; '.join(policy_notes)}); "
                f"routed to {chosen} via {active_policy}."
            )
        elif gmv_shielded:
            bypassed = ", ".join(f"{g} (risk {risks[g]:.2f})" for g in degrading_gws)
            strategy = "HIGH_VALUE_GMV_SHIELD"
            reason = (
                f"High-value order (Rs {ctx.amount:,.0f}) shielded from {bypassed}; "
                f"routed to {chosen} ({active_policy}, MDR {self.mdr_rates[chosen]*100:.2f}%)."
            )
        elif unpenalized_winner != chosen and risks[unpenalized_winner] >= 0.25:
            strategy = "PREDICTIVE_PREEMPTIVE_REROUTE"
            reason = (
                f"Pre-emptively bypassed {unpenalized_winner} (risk {risks[unpenalized_winner]:.2f}: "
                f"{risk_reasons[unpenalized_winner]}); routed to {chosen} via {active_policy}."
            )
        else:
            strategy = (
                "THOMPSON_SAMPLING_OPTIMIZED"
                if active_policy == "THOMPSON_SAMPLING"
                else "LINUCB_OPTIMIZED"
            )
            reason = (
                f"Selected {chosen} via {active_policy} (ONNX SR {sr_preds[chosen]*100:.1f}%, "
                f"MDR {self.mdr_rates[chosen]*100:.2f}%, risk {risks[chosen]:.2f})."
            )

        return chosen, fallbacks, strategy, sr_preds[chosen], risks[chosen], reason

    def update_online(
        self,
        ctx: PaymentContext,
        gateway: str,
        is_success: bool,
        gateway_latency_ms: float = 200.0,
    ) -> float:
        if gateway not in self.A:
            self._init_gateway_matrices(gateway)

        x = self._featurize(ctx)
        reward = self.compute_reward(is_success, gateway, gateway_latency_ms)

        self.A[gateway] = self.A[gateway] + (x @ x.T)
        self.b[gateway] = self.b[gateway] + (reward * x)

        succ_inc = 1.0 if is_success else 0.0
        if ctx.card_bin:
            s, t = self.bin_stats.get(ctx.card_bin, [2.0, 2.0])
            self.bin_stats[ctx.card_bin] = [s + succ_inc, t + 1.0]

        bank_net_key = f"{ctx.issuer_bank.upper()}_{ctx.card_network or ctx.payment_method}"
        s, t = self.bank_net_stats.get(bank_net_key, [2.0, 2.0])
        self.bank_net_stats[bank_net_key] = [s + succ_inc, t + 1.0]

        ms, mt = self.method_stats.get(ctx.payment_method, [90.0, 100.0])
        self.method_stats[ctx.payment_method] = [ms + succ_inc, mt + 1.0]

        return reward