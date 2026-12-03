import asyncio
import json
import os
import re
import urllib.request
import uuid
from typing import Any, Dict, List, Optional, Tuple

from .schemas import CopilotDiagnoseResponse, MerchantPolicyRule, PaymentContext


class PolicyStore:
    """
    Deterministic sub-0.1ms rule engine executed before bandit scoring.
    Rules are authored by merchants via the LLM Co-Pilot and deployed upon approval.
    """

    def __init__(self) -> None:
        self.rules: List[MerchantPolicyRule] = []

    def add_rule(self, rule: MerchantPolicyRule) -> MerchantPolicyRule:
        self.rules = [r for r in self.rules if r.rule_id != rule.rule_id]
        self.rules.append(rule)
        return rule

    def clear_rules(self) -> None:
        self.rules.clear()

    def _matches(
        self,
        rule: MerchantPolicyRule,
        ctx: PaymentContext,
        mdr_rate: float,
    ) -> bool:
        if not rule.enabled:
            return False
        if rule.min_amount is not None and ctx.amount < rule.min_amount:
            return False
        if rule.max_mdr is not None and mdr_rate <= rule.max_mdr:
            return False
        if rule.payment_method is not None and ctx.payment_method != rule.payment_method:
            return False
        if rule.issuer_bank is not None and ctx.issuer_bank.upper() != rule.issuer_bank.upper():
            return False
        return True

    def evaluate(
        self,
        ctx: PaymentContext,
        candidates: List[str],
        mdr_rates: Dict[str, float],
    ) -> Tuple[List[str], List[str], List[str]]:
        if not self.rules:
            return candidates, [], []

        blocked = set()
        preferred: List[str] = []
        applied_notes: List[str] = []

        for rule in self.rules:
            gw = rule.target_gateway.lower()
            if gw not in candidates:
                continue
            mdr = mdr_rates.get(gw, 0.02)
            if self._matches(rule, ctx, mdr):
                if rule.action == "BLOCK_GATEWAY":
                    blocked.add(gw)
                    applied_notes.append(f"Blocked {gw} ({rule.description})")
                elif rule.action == "PREFER_GATEWAY":
                    preferred.append(gw)
                    applied_notes.append(f"Boosted {gw} ({rule.description})")

        filtered = [g for g in candidates if g not in blocked]
        # Fail-safe: never leave checkout with 0 gateways
        if not filtered:
            return candidates, preferred, applied_notes
        return filtered, preferred, applied_notes


class MerchantCopilotAgent:
    """
    Control-plane LLM FinOps Assistant (never invoked on /v1/route hot path).
    Uses Gemini API when GEMINI_API_KEY is configured, with deterministic fallback.
    """

    def __init__(self) -> None:
        self.gemini_api_key = os.getenv("GEMINI_API_KEY", "").strip()
        self.gemini_model = os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip()

    def _sync_call_gemini(self, prompt: str, json_mode: bool = False) -> Optional[str]:
        if not self.gemini_api_key:
            return None

        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.gemini_model}:generateContent?key={self.gemini_api_key}"
        )
        gen_cfg: Dict[str, Any] = {"temperature": 0.2}
        if json_mode:
            gen_cfg["responseMimeType"] = "application/json"

        body = json.dumps(
            {
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": gen_cfg,
            }
        ).encode("utf-8")

        req = urllib.request.Request(
            url,
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=12.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return data["candidates"][0]["content"]["parts"][0]["text"]
        except Exception:
            return None

    async def diagnose(self, metrics_snapshot: Dict[str, Any]) -> CopilotDiagnoseResponse:
        gateways: Dict[str, Any] = metrics_snapshot.get("gateways", {})

        if self.gemini_api_key:
            prompt = (
                "You are Rautiq's FinOps Payment Co-Pilot. Analyze this live gateway telemetry JSON "
                "and respond ONLY with valid JSON containing keys: "
                "'summary' (2 crisp sentences in plain English), "
                "'root_causes' (list of 1-3 concrete findings), and "
                "'recommended_rules' (list of 1-2 plain-English routing rules the merchant can deploy). "
                f"Telemetry: {json.dumps(gateways)}"
            )
            raw = await asyncio.to_thread(self._sync_call_gemini, prompt, True)
            if raw:
                try:
                    parsed = json.loads(raw)
                    return CopilotDiagnoseResponse(
                        engine=f"gemini:{self.gemini_model}",
                        summary=str(parsed.get("summary", "Telemetry analyzed.")),
                        root_causes=[str(x) for x in parsed.get("root_causes", [])][:4],
                        recommended_rules=[str(x) for x in parsed.get("recommended_rules", [])][:3],
                    )
                except Exception:
                    pass

        # Deterministic real-time FinOps diagnosis fallback
        root_causes: List[str] = []
        recommendations: List[str] = []

        for gw, info in gateways.items():
            circuit = info.get("circuit", {})
            radar = info.get("predictive_radar", {})
            mdr = info.get("mdr_rate", 0.02)
            state = circuit.get("state", "CLOSED")
            sr_30s = circuit.get("window_sr_30s", 1.0)
            risk = radar.get("pre_failure_risk", 0.0)
            creep = radar.get("latency_creep_ms", 0.0)

            if state != "CLOSED":
                root_causes.append(
                    f"{gw} circuit breaker is {state} (30s SR dropped to {sr_30s*100:.1f}%)."
                )
                recommendations.append(f"Block {gw} for orders above 3000 until SR recovers")
            elif risk >= 0.45:
                root_causes.append(
                    f"{gw} shows pre-failure latency creep (+{creep:.0f}ms above baseline, risk {risk:.2f})."
                )
                recommendations.append(f"Block {gw} for orders above 5000")

            if mdr >= 0.0195 and state == "CLOSED" and risk < 0.30:
                recommendations.append(f"Prefer hdfc_direct for HDFC UPI to cut {mdr*100:.2f}% MDR")

        if not root_causes:
            summary = (
                "All payment gateways are operating inside nominal latency and success-rate bands. "
                "Rautiq is currently optimizing net margin across MDR fees and ONNX priors."
            )
            root_causes = ["Zero open circuit breakers and zero critical EWMA latency spikes detected."]
            if not recommendations:
                recommendations = ["Prefer hdfc_direct for HDFC UPI", "Block razorpay for orders above 5000"]
        else:
            summary = (
                f"Detected {len(root_causes)} active gateway degradation signal(s). "
                "Rautiq's predictive radar and silent cascade are shielding checkout conversion automatically."
            )

        return CopilotDiagnoseResponse(
            engine="rautiq-deterministic-finops",
            summary=summary,
            root_causes=root_causes[:4],
            recommended_rules=list(dict.fromkeys(recommendations))[:3],
        )

    async def compile_policy(
        self,
        instruction: str,
        known_gateways: List[str],
    ) -> MerchantPolicyRule:
        clean_text = instruction.strip()

        if self.gemini_api_key:
            prompt = (
                "Compile this merchant payment routing instruction into STRICT JSON with keys: "
                "action ('BLOCK_GATEWAY' or 'PREFER_GATEWAY'), "
                f"target_gateway (one of {known_gateways}), "
                "min_amount (float or null), max_mdr (float decimal like 0.018 or null), "
                "payment_method ('UPI', 'CARD', 'NETBANKING', or null), "
                "issuer_bank ('HDFC', 'SBI', 'ICICI', 'AXIS', or null), "
                "description (short 1-line summary). "
                f"Instruction: {clean_text}"
            )
            raw = await asyncio.to_thread(self._sync_call_gemini, prompt, True)
            if raw:
                try:
                    parsed = json.loads(raw)
                    gw = str(parsed.get("target_gateway", known_gateways[0])).lower()
                    if gw not in known_gateways:
                        gw = known_gateways[0]
                    return MerchantPolicyRule(
                        rule_id=f"pol_{uuid.uuid4().hex[:6]}",
                        description=str(parsed.get("description", clean_text)),
                        action=(
                            "PREFER_GATEWAY"
                            if parsed.get("action") == "PREFER_GATEWAY"
                            else "BLOCK_GATEWAY"
                        ),
                        target_gateway=gw,
                        min_amount=parsed.get("min_amount"),
                        max_mdr=parsed.get("max_mdr"),
                        payment_method=parsed.get("payment_method"),
                        issuer_bank=parsed.get("issuer_bank"),
                    )
                except Exception:
                    pass

        # Deterministic NLP fallback compiler
        lower = clean_text.lower()
        action = (
            "PREFER_GATEWAY"
            if any(w in lower for w in ("prefer", "route to", "prioritize", "favor", "use "))
            else "BLOCK_GATEWAY"
        )

        target_gw = known_gateways[0]
        for gw in known_gateways:
            if gw.lower() in lower or gw.replace("_", " ").lower() in lower:
                target_gw = gw
                break

        min_amount: Optional[float] = None
        amt_match = re.search(r"(?:above|over|>|>=)\s*(?:rs\.?|inr|\$)?\s*(\d+(?:\.\d+)?)", lower)
        if amt_match:
            min_amount = float(amt_match.group(1))

        max_mdr: Optional[float] = None
        mdr_match = re.search(r"mdr\s*(?:>|above|over)\s*(\d+(?:\.\d+)?)\s*%?", lower)
        if mdr_match:
            val = float(mdr_match.group(1))
            max_mdr = val / 100.0 if val > 0.2 else val

        payment_method: Optional[str] = None
        for pm in ("UPI", "CARD", "NETBANKING"):
            if pm.lower() in lower:
                payment_method = pm
                break

        issuer_bank: Optional[str] = None
        for bank in ("HDFC", "SBI", "ICICI", "AXIS"):
            if re.search(rf"\b{bank.lower()}\b", lower):
                issuer_bank = bank
                break

        return MerchantPolicyRule(
            rule_id=f"pol_{uuid.uuid4().hex[:6]}",
            description=clean_text,
            action=action,
            target_gateway=target_gw,
            min_amount=min_amount,
            max_mdr=max_mdr,
            payment_method=payment_method,
            issuer_bank=issuer_bank,
        )