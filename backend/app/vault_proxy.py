import asyncio
import hashlib
import json
import os
import urllib.error
import urllib.request
from typing import Any, Dict, Tuple

from .schemas import PaymentContext


class VaultTokenProxy:
    """
    Zero-PAN PCI Vault adapter supporting Basis Theory / Evervault outbound proxies
    with automatic local sandbox vault fallback.
    """

    def __init__(self) -> None:
        self.provider = os.getenv("VAULT_PROVIDER", "basis_theory").lower()
        self.proxy_url = os.getenv("VAULT_PROXY_URL", "").strip()
        self.api_key = os.getenv("VAULT_API_KEY", "").strip()

    @property
    def is_live_vault(self) -> bool:
        return bool(self.proxy_url and self.api_key)

    def ensure_token(self, ctx: PaymentContext) -> str:
        if ctx.payment_token:
            return ctx.payment_token
        seed = f"{ctx.transaction_id}:{ctx.card_bin or ctx.payment_method}:{ctx.issuer_bank}"
        digest = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:12]
        prefix = "ev_tok_" if self.provider == "evervault" else "bt_tok_"
        return f"{prefix}{digest}"

    def _sync_forward(
        self,
        destination_url: str,
        headers: Dict[str, str],
        payload: Dict[str, Any],
        timeout_sec: float = 6.0,
    ) -> Tuple[int, Dict[str, Any]]:
        req_headers = dict(headers)
        req_headers.setdefault("Content-Type", "application/json")

        if self.provider == "evervault":
            req_headers["x-evervault-api-key"] = self.api_key
            req_headers["x-evervault-destination"] = destination_url
        else:
            req_headers["BT-API-KEY"] = self.api_key
            req_headers["BT-PROXY-URL"] = destination_url

        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(self.proxy_url, data=body, headers=req_headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
                raw = resp.read().decode("utf-8")
                return resp.status, json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="ignore")
            return exc.code, {"error": raw or str(exc)}

    async def forward_tokenized(
        self,
        destination_url: str,
        headers: Dict[str, str],
        payload: Dict[str, Any],
    ) -> Tuple[int, Dict[str, Any]]:
        if not self.is_live_vault:
            return 200, {"vault_mode": "sandbox_vault_passthrough", "proxied": False}
        return await asyncio.to_thread(self._sync_forward, destination_url, headers, payload)