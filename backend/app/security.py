import json
import re
from typing import Any

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

FORBIDDEN_PCI_KEYS = {
    "pan",
    "card_number",
    "card_no",
    "raw_card",
    "cvv",
    "cvc",
    "security_code",
}

# Visa (13/16/19), Mastercard (16), Amex (15), Discover/RuPay (16)
CARD_PREFIX_RE = re.compile(
    r"^(?:4\d{12}(?:\d{3}|\d{6})?|5[1-5]\d{14}|2[2-7]\d{14}|3[47]\d{13}|(?:60|65|81|82)\d{14})$"
)


def _passes_luhn(digits: str) -> bool:
    total = 0
    for idx, ch in enumerate(digits[::-1]):
        n = int(ch)
        if idx % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def _contains_raw_pci_data(obj: Any) -> str | None:
    if isinstance(obj, dict):
        for key, value in obj.items():
            if str(key).lower().strip() in FORBIDDEN_PCI_KEYS:
                return f"Forbidden PCI field detected: '{key}'"
            found = _contains_raw_pci_data(value)
            if found:
                return found
    elif isinstance(obj, list):
        for item in obj:
            found = _contains_raw_pci_data(item)
            if found:
                return found
    elif isinstance(obj, (str, int)):
        cleaned = re.sub(r"[\s\-]", "", str(obj))
        if CARD_PREFIX_RE.match(cleaned) and _passes_luhn(cleaned):
            return "Raw card number (PAN) detected in request payload"
    return None


class ZeroPanPCIMiddleware:
    """Pure ASGI middleware enforcing a Zero-PAN PCI-DSS boundary with sub-0.1ms overhead."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] not in ("POST", "PUT", "PATCH"):
            await self.app(scope, receive, send)
            return

        body_chunks: list[bytes] = []
        while True:
            message: Message = await receive()
            if message["type"] == "http.request":
                body_chunks.append(message.get("body", b""))
                if not message.get("more_body", False):
                    break
            elif message["type"] == "http.disconnect":
                return

        full_body = b"".join(body_chunks)

        if full_body:
            try:
                parsed = json.loads(full_body)
                violation = _contains_raw_pci_data(parsed)
                if violation:
                    response = JSONResponse(
                        status_code=400,
                        content={
                            "error": "PCI_DSS_VIOLATION",
                            "detail": (
                                f"{violation}. Rautiq enforces a Zero-PAN boundary—"
                                "send vault tokens and 6-8 digit card_bin metadata only."
                            ),
                        },
                    )
                    await response(scope, receive, send)
                    return
            except (json.JSONDecodeError, UnicodeDecodeError):
                pass  # Malformed JSON ko FastAPI ke 422 handler par chhod dein

        body_sent = False

        async def replay_receive() -> Message:
            nonlocal body_sent
            if not body_sent:
                body_sent = True
                return {"type": "http.request", "body": full_body, "more_body": False}
            return await receive()

        await self.app(scope, replay_receive, send)