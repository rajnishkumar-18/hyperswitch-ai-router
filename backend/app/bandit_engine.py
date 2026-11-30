import random
from typing import Dict, List, Tuple

import numpy as np

from .circuit_breaker import GatewayCircuitBreaker
from .db import StateStore
from .onnx_scorer import OnnxSuccessScorer
from .schemas import PaymentContext


class AdaptiveBanditRouter:
    def __init__(
        self,
        state_store: StateStore,
        circuit_breaker: GatewayCircuitBreaker,
        onnx_scorer: OnnxSuccessScorer,
        alpha: float = 0.35,
        cost_weight: float = 2.5,
        cold_start_min_txns: int = 50,
        cold_start_cap: float = 0.05,
    ) -> None:
        self.store = state_store
        self.cb = circuit_breaker
        self.onnx = onnx_scorer
        self.alpha = alpha
        self.cost_weight = cost_weight
        self.cold_start_min_txns = cold_start_min_txns
        self.cold_start_cap = cold_start_cap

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

    def register_new_gateway(self, gateway_name: str, mdr_rate: float) -> None:
        gw = gateway_name.lower().strip()
        self.mdr_rates[gw] = mdr_rate
        if gw not in self.A:
            self._init_gateway_matrices(gw)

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

    def compute_reward(self, is_success: bool, gateway: str) -> float:
        mdr = self.mdr_rates.get(gateway, 0.02)
        return (1.0 if is_success else 0.0) - (self.cost_weight * mdr)

    def select_gateway(self, ctx: PaymentContext) -> Tuple[str, List[str], str, float]:
        x = self._featurize(ctx)
        all_gateways = list(self.mdr_rates.keys())

        healthy = [gw for gw in all_gateways if self.cb.get_state(gw) == "CLOSED"]
        half_open = [gw for gw in all_gateways if self.cb.get_state(gw) == "HALF_OPEN"]

        # 1. Canary recovery probe for HALF_OPEN gateways
        for gw in half_open:
            if random.random() < self.cb.canary_traffic_ratio(gw):
                fallbacks = [g for g in healthy if g != gw]
                return gw, fallbacks, "CANARY_RECOVERY_PROBE", self.onnx.predict_sr(ctx, gw)

        # 2. Fail-open safety if every gateway is OPEN
        if not healthy:
            ranked = sorted(all_gateways, key=lambda g: self.mdr_rates[g])
            return ranked[0], ranked[1:], "FAIL_OPEN_STATIC", 0.50

        # 3. 5% Capped Thompson Sampling for cold-start gateways (under 50 txns)
        cold_gateways = [
            gw for gw in healthy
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
                ts_scores[gw] = sample - (self.cost_weight * self.mdr_rates[gw])

            ranked_cold = sorted(ts_scores, key=ts_scores.get, reverse=True)
            chosen = ranked_cold[0]
            fallbacks = [g for g in (warm_gateways + ranked_cold[1:]) if g != chosen]
            return chosen, fallbacks, "COLD_START_THOMPSON_5PCT", self.onnx.predict_sr(ctx, chosen)

        # 4. LinUCB + ONNX Prior + MDR Cost Optimization
        candidates = warm_gateways if warm_gateways else healthy
        scores: Dict[str, float] = {}
        sr_preds: Dict[str, float] = {}

        for gw in candidates:
            A_inv = np.linalg.inv(self.A[gw])
            theta = A_inv @ self.b[gw]
            exploit = float((theta.T @ x).item())
            explore = self.alpha * float(np.sqrt((x.T @ A_inv @ x).item()))
            onnx_sr = self.onnx.predict_sr(ctx, gw)
            mdr_penalty = self.cost_weight * self.mdr_rates[gw]

            sr_preds[gw] = onnx_sr
            scores[gw] = exploit + explore + (0.20 * onnx_sr) - mdr_penalty

        ranked = sorted(candidates, key=scores.get, reverse=True)
        chosen = ranked[0]
        return chosen, ranked[1:], "LINUCB_OPTIMIZED", sr_preds[chosen]

    def update_online(self, ctx: PaymentContext, gateway: str, is_success: bool) -> float:
        if gateway not in self.A:
            self._init_gateway_matrices(gateway)

        x = self._featurize(ctx)
        reward = self.compute_reward(is_success, gateway)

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