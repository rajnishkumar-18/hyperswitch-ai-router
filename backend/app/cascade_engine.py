import time
from typing import Dict, List, Optional

from fastapi import BackgroundTasks

from .bandit_engine import AdaptiveBanditRouter
from .circuit_breaker import GatewayCircuitBreaker
from .connectors import PaymentConnectorHub
from .db import StateStore
from .predictive_radar import PredictiveFailureRadar
from .schemas import AttemptLog, ExecuteHealingRequest, ExecuteHealingResponse
from .vault_proxy import VaultTokenProxy

HARD_DECLINE_CODES = {
    "INSUFFICIENT_FUNDS",
    "STOLEN_CARD",
    "LOST_CARD",
    "INVALID_PIN",
    "INVALID_CVV",
    "CARD_EXPIRED",
    "FRAUD_SUSPECTED",
    "DO_NOT_RETRY",
}


class AutonomousCascadeEngine:
    """
    Executes tokenized payments with idempotency protection, hard vs. soft decline
    classification, silent backup-acquirer retries, and real-time AI feedback loops.
    """

    def __init__(
        self,
        router_engine: AdaptiveBanditRouter,
        circuit_breaker: GatewayCircuitBreaker,
        predictive_radar: PredictiveFailureRadar,
        state_store: StateStore,
        vault_proxy: VaultTokenProxy,
        connector_hub: PaymentConnectorHub,
    ) -> None:
        self.router = router_engine
        self.cb = circuit_breaker
        self.radar = predictive_radar
        self.store = state_store
        self.vault = vault_proxy
        self.connectors = connector_hub
        self.idempotency_cache: Dict[str, ExecuteHealingResponse] = {}

    def classify_decline(self, error_code: Optional[str]) -> str:
        if error_code and error_code.upper() in HARD_DECLINE_CODES:
            return "HARD"
        return "SOFT"

    async def execute_with_healing(
        self,
        req: ExecuteHealingRequest,
        bg: Optional[BackgroundTasks] = None,
    ) -> ExecuteHealingResponse:
        t_start = time.perf_counter()
        ctx = req.context
        idem_key = req.idempotency_key or f"idem_{ctx.transaction_id}"

        # Idempotency guard: prevent duplicate charges on client retries
        if idem_key in self.idempotency_cache:
            return self.idempotency_cache[idem_key]

        vault_token = self.vault.ensure_token(ctx)
        primary, fallbacks, _, _, _, _ = self.router.select_gateway(ctx)
        ordered_gateways: List[str] = [primary] + [g for g in fallbacks if g != primary]
        max_attempts = min(len(ordered_gateways), 1 + req.max_retries)

        attempts: List[AttemptLog] = []
        final_status = "FAILED_ALL_RETRIES"
        winning_gateway: Optional[str] = None

        for idx in range(max_attempts):
            gw = ordered_gateways[idx]
            attempt_no = idx + 1
            attempt_idem = f"{idem_key}_try{attempt_no}"

            is_ok, lat_ms, err_code, exec_mode = await self.connectors.execute_on_gateway(
                gateway=gw,
                ctx=ctx,
                vault_token=vault_token,
                idempotency_key=attempt_idem,
                chaos_rules=self.cb.chaos_rules,
                use_live_sandbox=req.use_live_sandbox,
            )

            # Live closed-loop learning on every attempt
            reward = self.router.update_online(ctx, gw, is_ok, lat_ms)
            self.radar.record_outcome(gw, ctx.payment_method, ctx.issuer_bank, lat_ms, is_ok, err_code)
            self.cb.record_outcome(gw, is_ok, lat_ms, err_code)

            if bg is not None:
                bg.add_task(self.store.atomic_update_gateway, gw, reward, is_ok, lat_ms)
                bg.add_task(
                    self.store.log_to_postgres,
                    f"{ctx.transaction_id}_a{attempt_no}",
                    gw,
                    ctx.payment_method,
                    ctx.issuer_bank,
                    ctx.amount,
                    is_ok,
                    lat_ms,
                    err_code,
                    reward,
                )

            if is_ok:
                action = (
                    "PRIMARY_APPROVED"
                    if attempt_no == 1
                    else f"SILENT_HEAL_SUCCEEDED_ON_{gw.upper()}"
                )
                attempts.append(
                    AttemptLog(
                        attempt=attempt_no,
                        gateway=gw,
                        execution_mode=exec_mode,
                        vault_token=vault_token,
                        is_success=True,
                        latency_ms=round(lat_ms, 1),
                        error_code=None,
                        decline_type=None,
                        action_taken=action,
                    )
                )
                final_status = "SUCCESS"
                winning_gateway = gw
                break

            decline_type = self.classify_decline(err_code)
            if decline_type == "HARD":
                attempts.append(
                    AttemptLog(
                        attempt=attempt_no,
                        gateway=gw,
                        execution_mode=exec_mode,
                        vault_token=vault_token,
                        is_success=False,
                        latency_ms=round(lat_ms, 1),
                        error_code=err_code,
                        decline_type="HARD",
                        action_taken="STOPPED_HARD_DECLINE_PROTECTED_FRAUD_SCORE",
                    )
                )
                final_status = "FAILED_HARD_DECLINE"
                break

            has_next = attempt_no < max_attempts
            next_gw = ordered_gateways[idx + 1] if has_next else None
            attempts.append(
                AttemptLog(
                    attempt=attempt_no,
                    gateway=gw,
                    execution_mode=exec_mode,
                    vault_token=vault_token,
                    is_success=False,
                    latency_ms=round(lat_ms, 1),
                    error_code=err_code,
                    decline_type="SOFT",
                    action_taken=(
                        f"PAYLOAD_REWRITTEN_SILENT_CASCADE_TO_{next_gw.upper()}"
                        if next_gw
                        else "SOFT_DECLINE_RETRIES_EXHAUSTED"
                    ),
                )
            )

        smart_fallback = None
        if final_status == "FAILED_ALL_RETRIES" and ctx.payment_method == "CARD":
            smart_fallback = "UPI_INTENT"

        response = ExecuteHealingResponse(
            transaction_id=ctx.transaction_id,
            idempotency_key=idem_key,
            final_status=final_status,
            winning_gateway=winning_gateway,
            total_attempts=len(attempts),
            healed_silently=(final_status == "SUCCESS" and len(attempts) > 1),
            smart_checkout_fallback=smart_fallback,
            attempts=attempts,
            total_elapsed_ms=round((time.perf_counter() - t_start) * 1000.0, 2),
        )

        if len(self.idempotency_cache) >= 1000:
            self.idempotency_cache.clear()
        self.idempotency_cache[idem_key] = response
        return response