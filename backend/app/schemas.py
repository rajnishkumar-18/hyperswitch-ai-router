from typing import List, Literal, Optional
from pydantic import BaseModel, Field


class PaymentContext(BaseModel):
    transaction_id: str = Field(..., examples=["txn_98a7bc12"])
    amount: float = Field(..., gt=0, examples=[1499.0])
    currency: str = Field(default="INR")
    payment_method: Literal["UPI", "CARD", "NETBANKING"] = "UPI"
    issuer_bank: str = Field(..., examples=["HDFC", "SBI", "ICICI", "AXIS"])
    card_bin: Optional[str] = Field(default=None, min_length=6, max_length=8, examples=["411111"])
    card_network: Optional[Literal["VISA", "MASTERCARD", "RUPAY"]] = None
    payment_token: Optional[str] = Field(default=None, examples=["bt_tok_9a8f7c6d"])
    hour_of_day: int = Field(default=20, ge=0, le=23)
    routing_policy: Literal["AUTO", "LINUCB", "THOMPSON_SAMPLING"] = "AUTO"


class RouteResponse(BaseModel):
    transaction_id: str
    selected_gateway: str
    fallback_gateways: List[str]
    routing_strategy: Literal[
        "LINUCB_OPTIMIZED",
        "THOMPSON_SAMPLING_OPTIMIZED",
        "PREDICTIVE_PREEMPTIVE_REROUTE",
        "HIGH_VALUE_GMV_SHIELD",
        "POLICY_GUARDRAIL_OPTIMIZED",
        "COLD_START_THOMPSON_5PCT",
        "CANARY_RECOVERY_PROBE",
        "FAIL_OPEN_STATIC",
    ]
    predicted_sr: float
    mdr_rate: float
    pre_failure_risk: float = 0.0
    decision_reason: str = ""
    decision_latency_ms: float


class FeedbackRequest(BaseModel):
    transaction_id: str
    gateway: str
    context: PaymentContext
    is_success: bool
    gateway_latency_ms: float = Field(..., ge=0)
    error_code: Optional[str] = Field(default=None, examples=["U30", "Z9", "ISSUER_DOWN"])


class ChaosConfigRequest(BaseModel):
    gateway: str
    failure_rate: float = Field(..., ge=0.0, le=1.0)
    extra_latency_ms: float = Field(default=0.0, ge=0.0, le=15000.0)


class NewGatewayRequest(BaseModel):
    gateway_name: str
    mdr_rate: float = Field(..., ge=0.0, le=0.05)


class PolicyModeRequest(BaseModel):
    policy_mode: Literal["LINUCB", "THOMPSON_SAMPLING"]


class MaintenanceWindowRequest(BaseModel):
    issuer_bank: str = Field(..., examples=["HDFC", "SBI"])
    start_hour: int = Field(default=2, ge=0, le=23)
    end_hour: int = Field(default=3, ge=0, le=23)
    force_active: bool = Field(default=True)


# --- Sprint 3: Autonomous Self-Healing & Co-Pilot Schemas ---

class ExecuteHealingRequest(BaseModel):
    context: PaymentContext
    max_retries: int = Field(default=2, ge=0, le=3)
    idempotency_key: Optional[str] = Field(default=None, examples=["idem_order_1001"])
    use_live_sandbox: bool = Field(default=False)


class AttemptLog(BaseModel):
    attempt: int
    gateway: str
    execution_mode: str
    vault_token: str
    is_success: bool
    latency_ms: float
    error_code: Optional[str] = None
    decline_type: Optional[Literal["HARD", "SOFT"]] = None
    action_taken: str


class ExecuteHealingResponse(BaseModel):
    transaction_id: str
    idempotency_key: str
    final_status: Literal["SUCCESS", "FAILED_HARD_DECLINE", "FAILED_ALL_RETRIES"]
    winning_gateway: Optional[str] = None
    total_attempts: int
    healed_silently: bool
    smart_checkout_fallback: Optional[str] = None
    attempts: List[AttemptLog]
    total_elapsed_ms: float


class MerchantPolicyRule(BaseModel):
    rule_id: str
    description: str
    action: Literal["BLOCK_GATEWAY", "PREFER_GATEWAY"]
    target_gateway: str
    min_amount: Optional[float] = None
    max_mdr: Optional[float] = None
    payment_method: Optional[Literal["UPI", "CARD", "NETBANKING"]] = None
    issuer_bank: Optional[str] = None
    enabled: bool = True


class PolicyCompileRequest(BaseModel):
    instruction: str = Field(
        ...,
        examples=["Block razorpay for orders above 5000", "Prefer hdfc_direct for HDFC UPI"],
    )


class CopilotDiagnoseResponse(BaseModel):
    engine: str
    summary: str
    root_causes: List[str]
    recommended_rules: List[str]