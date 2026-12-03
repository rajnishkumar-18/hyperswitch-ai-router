import asyncio
import base64
import json
import os
import random
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, Optional, Tuple

from .schemas import PaymentContext
from .vault_proxy import VaultTokenProxy

BASE_SR = {
    "razorpay": 0.94,
    "payu": 0.93,
    "cashfree": 0.92,
    "hdfc_direct": 0.96,
    "stripe": 0.95,
}


class PaymentConnectorHub:
    """
    Executes tokenized payment payloads on live Stripe/Razorpay Test Mode sandboxes
    or high-fidelity simulated acquirers while respecting active chaos rules.
    """

    def __init__(self, vault_proxy: VaultTokenProxy) -> None:
        self.vault = vault_proxy
        self.stripe_key = os.getenv("STRIPE_SECRET_KEY", "").strip()
        self.razorpay_key_id = os.getenv("RAZORPAY_KEY_ID", "").strip()
        self.razorpay_key_secret = os.getenv("RAZORPAY_KEY_SECRET", "").strip()

    def live_connectors_status(self) -> Dict[str, str]:
        return {
            "stripe": "live_test_mode" if self.stripe_key else "sandbox_sim",
            "razorpay": (
                "live_test_mode"
                if (self.razorpay_key_id and self.razorpay_key_secret)
                else "sandbox_sim"
            ),
            "vault_proxy": self.vault.provider if self.vault.is_live_vault else "sandbox_vault",
        }

    def _call_stripe_sandbox(
        self,
        ctx: PaymentContext,
        vault_token: str,
        idempotency_key: str,
    ) -> Tuple[bool, float, Optional[str], str]:
        t0 = time.perf_counter()
        amount_minor = max(100, int(round(ctx.amount * 100)))
        form_data = urllib.parse.urlencode(
            {
                "amount": str(amount_minor),
                "currency": ctx.currency.lower(),
                "payment_method_types[]": "card",
                "metadata[rautiq_txn_id]": ctx.transaction_id,
                "metadata[vault_token]": vault_token,
            }
        ).encode("utf-8")

        req = urllib.request.Request(
            "https://api.stripe.com/v1/payment_intents",
            data=form_data,
            headers={
                "Authorization": f"Bearer {self.stripe_key}",
                "Idempotency-Key": idempotency_key,
                "Content-Type": "application/x-www-form-urlencoded",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=6.0) as resp:
                elapsed = (time.perf_counter() - t0) * 1000.0
                return 200 <= resp.status < 300, elapsed, None, "LIVE_STRIPE_SANDBOX"
        except urllib.error.HTTPError as exc:
            elapsed = (time.perf_counter() - t0) * 1000.0
            code = "504" if exc.code >= 500 else f"STRIPE_HTTP_{exc.code}"
            return False, elapsed, code, "LIVE_STRIPE_SANDBOX"
        except Exception:
            elapsed = (time.perf_counter() - t0) * 1000.0
            return False, elapsed, "GATEWAY_TIMEOUT", "LIVE_STRIPE_SANDBOX"

    def _call_razorpay_sandbox(
        self,
        ctx: PaymentContext,
        vault_token: str,
        idempotency_key: str,
    ) -> Tuple[bool, float, Optional[str], str]:
        t0 = time.perf_counter()
        amount_paise = max(100, int(round(ctx.amount * 100)))
        auth_raw = f"{self.razorpay_key_id}:{self.razorpay_key_secret}".encode("utf-8")
        auth_b64 = base64.b64encode(auth_raw).decode("utf-8")

        payload = {
            "amount": amount_paise,
            "currency": ctx.currency.upper(),
            "receipt": ctx.transaction_id[:40],
            "notes": {
                "vault_token": vault_token,
                "idempotency_key": idempotency_key,
                "issuer_bank": ctx.issuer_bank,
            },
        }
        req = urllib.request.Request(
            "https://api.razorpay.com/v1/orders",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": f"Basic {auth_b64}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=6.0) as resp:
                elapsed = (time.perf_counter() - t0) * 1000.0
                return 200 <= resp.status < 300, elapsed, None, "LIVE_RAZORPAY_SANDBOX"
        except urllib.error.HTTPError as exc:
            elapsed = (time.perf_counter() - t0) * 1000.0
            code = "504" if exc.code >= 500 else f"RZP_HTTP_{exc.code}"
            return False, elapsed, code, "LIVE_RAZORPAY_SANDBOX"
        except Exception:
            elapsed = (time.perf_counter() - t0) * 1000.0
            return False, elapsed, "GATEWAY_TIMEOUT", "LIVE_RAZORPAY_SANDBOX"

    async def execute_on_gateway(
        self,
        gateway: str,
        ctx: PaymentContext,
        vault_token: str,
        idempotency_key: str,
        chaos_rules: Dict[str, Dict[str, float]],
        use_live_sandbox: bool = False,
    ) -> Tuple[bool, float, Optional[str], str]:
        gw = gateway.lower()
        rule = chaos_rules.get(gw, {"failure_rate": 0.0, "extra_latency_ms": 0.0})
        has_active_chaos = rule.get("failure_rate", 0.0) > 0.0 or rule.get("extra_latency_ms", 0.0) > 0.0

        # Execute real live test API when requested, credentials exist, and no chaos is injected on this gateway
        if use_live_sandbox and not has_active_chaos:
            if gw == "stripe" and self.stripe_key:
                return await asyncio.to_thread(
                    self._call_stripe_sandbox, ctx, vault_token, idempotency_key
                )
            if gw == "razorpay" and self.razorpay_key_id and self.razorpay_key_secret:
                return await asyncio.to_thread(
                    self._call_razorpay_sandbox, ctx, vault_token, idempotency_key
                )

        # Simulated acquirer execution honoring Chaos Console fault injection
        base_sr = BASE_SR.get(gw, 0.93)
        effective_sr = max(0.05, base_sr * (1.0 - rule.get("failure_rate", 0.0)))
        is_ok = random.random() < effective_sr
        latency_ms = round(random.uniform(115.0, 240.0) + rule.get("extra_latency_ms", 0.0), 1)

        if is_ok:
            return True, latency_ms, None, "SANDBOX_VAULT_SIM"

        if latency_ms >= 2200.0:
            err_code = "GATEWAY_TIMEOUT"
        elif rule.get("failure_rate", 0.0) >= 0.40:
            err_code = random.choice(["504", "ISSUER_TIMEOUT", "PROCESSOR_DOWN", "U30"])
        else:
            # Mix of soft declines (75%) and hard declines (25%) during normal traffic
            err_code = (
                random.choice(["ISSUER_TIMEOUT", "DO_NOT_HONOR", "U30", "Z9"])
                if random.random() < 0.75
                else random.choice(["INSUFFICIENT_FUNDS", "INVALID_PIN"])
            )

        return False, latency_ms, err_code, "SANDBOX_VAULT_SIM"