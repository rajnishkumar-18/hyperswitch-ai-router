import time
from contextlib import asynccontextmanager
from typing import Dict, List

from dotenv import load_dotenv
from fastapi import BackgroundTasks, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .bandit_engine import AdaptiveBanditRouter
from .cascade_engine import AutonomousCascadeEngine
from .circuit_breaker import GatewayCircuitBreaker
from .connectors import PaymentConnectorHub
from .copilot_agent import MerchantCopilotAgent, PolicyStore
from .db import StateStore
from .onnx_scorer import OnnxSuccessScorer
from .predictive_radar import PredictiveFailureRadar
from .schemas import (
    ChaosConfigRequest,
    CopilotDiagnoseResponse,
    ExecuteHealingRequest,
    ExecuteHealingResponse,
    FeedbackRequest,
    MaintenanceWindowRequest,
    MerchantPolicyRule,
    NewGatewayRequest,
    PaymentContext,
    PolicyCompileRequest,
    PolicyModeRequest,
    RouteResponse,
)
from .security import ZeroPanPCIMiddleware
from .vault_proxy import VaultTokenProxy

load_dotenv()

state_store = StateStore()
circuit_breaker = GatewayCircuitBreaker()
onnx_scorer = OnnxSuccessScorer()
predictive_radar = PredictiveFailureRadar()
policy_store = PolicyStore()
vault_proxy = VaultTokenProxy()
connector_hub = PaymentConnectorHub(vault_proxy)
copilot_agent = MerchantCopilotAgent()

router_engine = AdaptiveBanditRouter(
    state_store,
    circuit_breaker,
    onnx_scorer,
    predictive_radar=predictive_radar,
    policy_store=policy_store,
)
cascade_engine = AutonomousCascadeEngine(
    router_engine=router_engine,
    circuit_breaker=circuit_breaker,
    predictive_radar=predictive_radar,
    state_store=state_store,
    vault_proxy=vault_proxy,
    connector_hub=connector_hub,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await state_store.connect(list(router_engine.mdr_rates.keys()))
    yield
    await state_store.close()


app = FastAPI(
    title="Rautiq — Autonomous AI Payment Router",
    version="2.2.0",
    lifespan=lifespan,
)

# Register Zero-PAN middleware before CORS so 400 PCI responses still include CORS headers
app.add_middleware(ZeroPanPCIMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


def _build_metrics_snapshot() -> Dict[str, object]:
    summary = {}
    for gw in router_engine.mdr_rates:
        cached = state_store.get_cached_stats(gw)
        total = cached["total_txns"]
        succ = cached["success_txns"]
        summary[gw] = {
            "mdr_rate": router_engine.mdr_rates[gw],
            "total_txns": int(total),
            "lifetime_sr": round(succ / total, 4) if total else 1.0,
            "cold_start_mode": total < router_engine.cold_start_min_txns,
            "circuit": circuit_breaker.get_health_summary(gw),
            "predictive_radar": predictive_radar.get_gateway_summary(gw),
            "chaos": circuit_breaker.chaos_rules.get(gw, {"failure_rate": 0.0, "extra_latency_ms": 0.0}),
        }
    return {
        "active_policy": router_engine.policy_mode,
        "active_merchant_rules": len(policy_store.rules),
        "connectors": connector_hub.live_connectors_status(),
        "gateways": summary,
    }


@app.get("/")
async def root() -> Dict[str, object]:
    return {
        "service": "Rautiq — Autonomous AI Payment Router",
        "version": "2.2.0",
        "status": "live",
        "pci_boundary": "zero_pan_enforced",
        "predictive_radar": "active",
        "self_healing_cascade": "active",
        "copilot_control_plane": "active",
        "active_policy": router_engine.policy_mode,
        "connectors": connector_hub.live_connectors_status(),
        "compatible_with": ["Hyperswitch", "Stripe", "Razorpay", "Custom Orchestrators"],
        "health": "/health",
        "docs": "/docs",
    }


@app.get("/health")
async def health_check() -> Dict[str, object]:
    return {
        "status": "ok",
        "service": "rautiq-router",
        "version": "2.2.0",
        "redis_mode": "upstash_lua" if state_store.redis_client else "local_ram",
        "onnx_loaded": str(onnx_scorer.session is not None),
        "pci_guardrail": "active",
        "predictive_radar": "active",
        "self_healing_cascade": "active",
        "active_policy": router_engine.policy_mode,
        "active_merchant_rules": len(policy_store.rules),
        "connectors": connector_hub.live_connectors_status(),
    }


@app.post("/v1/route", response_model=RouteResponse)
async def route_payment(ctx: PaymentContext) -> RouteResponse:
    t0 = time.perf_counter()
    selected, fallbacks, strategy, pred_sr, risk_score, reason = router_engine.select_gateway(ctx)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    return RouteResponse(
        transaction_id=ctx.transaction_id,
        selected_gateway=selected,
        fallback_gateways=fallbacks,
        routing_strategy=strategy,
        predicted_sr=round(pred_sr, 4),
        mdr_rate=router_engine.mdr_rates[selected],
        pre_failure_risk=round(risk_score, 4),
        decision_reason=reason,
        decision_latency_ms=round(elapsed_ms, 3),
    )


@app.post("/v1/execute_with_healing", response_model=ExecuteHealingResponse)
async def execute_with_healing(
    req: ExecuteHealingRequest,
    bg: BackgroundTasks,
) -> ExecuteHealingResponse:
    return await cascade_engine.execute_with_healing(req, bg=bg)


@app.post("/v1/feedback")
async def record_feedback(payload: FeedbackRequest, bg: BackgroundTasks) -> Dict[str, str | float]:
    reward = router_engine.update_online(
        payload.context,
        payload.gateway,
        payload.is_success,
        payload.gateway_latency_ms,
    )
    predictive_radar.record_outcome(
        payload.gateway,
        payload.context.payment_method,
        payload.context.issuer_bank,
        payload.gateway_latency_ms,
        payload.is_success,
        payload.error_code,
    )
    circuit_breaker.record_outcome(
        payload.gateway,
        payload.is_success,
        payload.gateway_latency_ms,
        payload.error_code,
    )

    bg.add_task(
        state_store.atomic_update_gateway,
        payload.gateway,
        reward,
        payload.is_success,
        payload.gateway_latency_ms,
    )
    bg.add_task(
        state_store.log_to_postgres,
        payload.transaction_id,
        payload.gateway,
        payload.context.payment_method,
        payload.context.issuer_bank,
        payload.context.amount,
        payload.is_success,
        payload.gateway_latency_ms,
        payload.error_code,
        reward,
    )
    return {"status": "accepted", "computed_reward": round(reward, 4)}


# --- Control Plane: LLM Merchant Co-Pilot & Policy Guardrails ---

@app.post("/v1/copilot/diagnose", response_model=CopilotDiagnoseResponse)
async def copilot_diagnose() -> CopilotDiagnoseResponse:
    return await copilot_agent.diagnose(_build_metrics_snapshot())


@app.post("/v1/copilot/compile-policy", response_model=MerchantPolicyRule)
async def copilot_compile_policy(req: PolicyCompileRequest) -> MerchantPolicyRule:
    return await copilot_agent.compile_policy(req.instruction, list(router_engine.mdr_rates.keys()))


@app.post("/v1/copilot/policies/approve", response_model=MerchantPolicyRule)
async def approve_merchant_policy(rule: MerchantPolicyRule) -> MerchantPolicyRule:
    return policy_store.add_rule(rule)


@app.get("/v1/copilot/policies", response_model=List[MerchantPolicyRule])
async def list_merchant_policies() -> List[MerchantPolicyRule]:
    return policy_store.rules


@app.delete("/v1/copilot/policies")
async def clear_merchant_policies() -> Dict[str, str]:
    policy_store.clear_rules()
    return {"status": "all_merchant_policies_cleared"}


@app.post("/v1/policy/mode")
async def update_policy_mode(req: PolicyModeRequest) -> Dict[str, str]:
    router_engine.set_policy_mode(req.policy_mode)
    return {"status": "updated", "active_policy": router_engine.policy_mode}


@app.post("/v1/radar/maintenance")
async def set_maintenance_window(req: MaintenanceWindowRequest) -> Dict[str, object]:
    predictive_radar.set_maintenance_window(
        req.issuer_bank,
        req.start_hour,
        req.end_hour,
        req.force_active,
    )
    return {
        "status": "maintenance_window_active",
        "issuer_bank": req.issuer_bank.upper(),
        "window_hours": [req.start_hour, req.end_hour],
        "force_active": req.force_active,
    }


@app.post("/v1/gateways/register")
async def register_gateway(req: NewGatewayRequest) -> Dict[str, str | float]:
    router_engine.register_new_gateway(req.gateway_name, req.mdr_rate)
    return {
        "status": "registered_cold_start",
        "gateway": req.gateway_name.lower(),
        "exploration_cap": "5% until 50 txns",
    }


@app.post("/v1/chaos/inject")
async def inject_chaos(req: ChaosConfigRequest) -> Dict[str, object]:
    circuit_breaker.chaos_rules[req.gateway] = {
        "failure_rate": req.failure_rate,
        "extra_latency_ms": req.extra_latency_ms,
    }
    return {
        "status": "chaos_active",
        "gateway": req.gateway,
        "rules": circuit_breaker.chaos_rules[req.gateway],
    }


@app.post("/v1/chaos/reset")
async def reset_chaos() -> Dict[str, str]:
    circuit_breaker.chaos_rules.clear()
    predictive_radar.reset_signals()
    return {"status": "all_gateways_recovered"}


@app.get("/v1/metrics")
async def get_metrics() -> Dict[str, object]:
    return _build_metrics_snapshot()