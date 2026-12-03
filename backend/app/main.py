import time
from contextlib import asynccontextmanager
from typing import Dict

from dotenv import load_dotenv
from fastapi import BackgroundTasks, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .bandit_engine import AdaptiveBanditRouter
from .circuit_breaker import GatewayCircuitBreaker
from .db import StateStore
from .onnx_scorer import OnnxSuccessScorer
from .schemas import (
    ChaosConfigRequest,
    FeedbackRequest,
    NewGatewayRequest,
    PaymentContext,
    RouteResponse,
)
from .security import ZeroPanPCIMiddleware

load_dotenv()

state_store = StateStore()
circuit_breaker = GatewayCircuitBreaker()
onnx_scorer = OnnxSuccessScorer()
router_engine = AdaptiveBanditRouter(state_store, circuit_breaker, onnx_scorer)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await state_store.connect(list(router_engine.mdr_rates.keys()))
    yield
    await state_store.close()


app = FastAPI(
    title="Rautiq — Autonomous AI Payment Router",
    version="2.0.0",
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


@app.get("/")
async def root() -> Dict[str, object]:
    return {
        "service": "Rautiq — Autonomous AI Payment Router",
        "version": "2.0.0",
        "status": "live",
        "pci_boundary": "zero_pan_enforced",
        "compatible_with": ["Hyperswitch", "Stripe", "Razorpay", "Custom Orchestrators"],
        "health": "/health",
        "docs": "/docs",
    }


@app.get("/health")
async def health_check() -> Dict[str, str]:
    return {
        "status": "ok",
        "service": "rautiq-router",
        "redis_mode": "upstash_lua" if state_store.redis_client else "local_ram",
        "onnx_loaded": str(onnx_scorer.session is not None),
        "pci_guardrail": "active",
    }


@app.post("/v1/route", response_model=RouteResponse)
async def route_payment(ctx: PaymentContext) -> RouteResponse:
    t0 = time.perf_counter()
    selected, fallbacks, strategy, pred_sr = router_engine.select_gateway(ctx)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    return RouteResponse(
        transaction_id=ctx.transaction_id,
        selected_gateway=selected,
        fallback_gateways=fallbacks,
        routing_strategy=strategy,
        predicted_sr=round(pred_sr, 4),
        mdr_rate=router_engine.mdr_rates[selected],
        decision_latency_ms=round(elapsed_ms, 3),
    )


@app.post("/v1/feedback")
async def record_feedback(payload: FeedbackRequest, bg: BackgroundTasks) -> Dict[str, str | float]:
    reward = router_engine.update_online(payload.context, payload.gateway, payload.is_success)
    circuit_breaker.record_outcome(
        payload.gateway, payload.is_success, payload.gateway_latency_ms, payload.error_code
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
    return {"status": "chaos_active", "gateway": req.gateway, "rules": circuit_breaker.chaos_rules[req.gateway]}


@app.post("/v1/chaos/reset")
async def reset_chaos() -> Dict[str, str]:
    circuit_breaker.chaos_rules.clear()
    return {"status": "all_gateways_recovered"}


@app.get("/v1/metrics")
async def get_metrics() -> Dict[str, object]:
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
            "chaos": circuit_breaker.chaos_rules.get(gw, {"failure_rate": 0.0, "extra_latency_ms": 0.0}),
        }
    return {"gateways": summary}