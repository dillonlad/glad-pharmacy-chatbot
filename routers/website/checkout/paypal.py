"""
PayPal Orders v2 and Payments v2 calls for website orders (create, authorize, capture, void, refund).

Uses the same PAYPAL_* settings as paypal_handler.py. For local testing point it at the sandbox:
PAYPAL_URL=https://api-m.sandbox.paypal.com with sandbox app credentials in PAYPAL_CLIENT_ID and
PAYPAL_LIVE_SECRET.
"""

import threading
import time
from decimal import Decimal
from logging import getLogger
from typing import Any, Optional

import httpx

from paypal_handler import PayPalConfig

logger = getLogger("fastapi")

_TIMEOUT = httpx.Timeout(20.0, connect=5.0)
_token_lock = threading.Lock()
_token: dict[str, Any] = {"value": None, "expires": 0.0, "key": None}


class PayPalError(Exception):
    """A PayPal API call failed. issue is PayPal's first issue code (e.g. INSTRUMENT_DECLINED), if any."""

    def __init__(self, status: int, body: Any):
        self.status = status
        self.body = body
        details = (body.get("details") if isinstance(body, dict) else None) or []
        self.issue: Optional[str] = details[0].get("issue") if details else None
        name = body.get("name") if isinstance(body, dict) else None
        super().__init__(f"PayPal {status} {self.issue or name or ''}".strip())


def _settings() -> PayPalConfig:
    return PayPalConfig()


def _access_token(settings: PayPalConfig) -> str:
    """Client-credentials token, reused until a minute before it expires."""
    key = (settings.url, settings.client_id)
    with _token_lock:
        if _token["value"] and _token["key"] == key and time.monotonic() < _token["expires"]:
            return _token["value"]
        response = httpx.post(
            settings.url + settings.auth_uri,
            auth=(settings.client_id, settings.live_secret),
            data=settings.auth_data,
            headers=settings.auth_headers,
            timeout=_TIMEOUT,
        )
        if response.status_code != 200:
            raise PayPalError(response.status_code, _json(response))
        body = response.json()
        _token.update(value=body["access_token"], expires=time.monotonic() + int(body.get("expires_in", 300)) - 60, key=key)
        return _token["value"]


def _json(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        return response.text


def _call(method: str, path: str, request_id: Optional[str] = None, body: Optional[dict] = None) -> dict:
    settings = _settings()
    headers = {
        "Authorization": f"Bearer {_access_token(settings)}",
        "Content-Type": "application/json",
        "Prefer": "return=representation",
    }
    if request_id:
        # Idempotency: PayPal returns the first result if the same request is sent again.
        headers["PayPal-Request-Id"] = request_id
    response = httpx.request(method, settings.url + path, headers=headers, json=body, timeout=_TIMEOUT)
    if response.status_code >= 400:
        error = PayPalError(response.status_code, _json(response))
        debug_id = response.headers.get("paypal-debug-id")
        logger.warning("PayPal %s %s failed: %s (debug id %s)", method, path, error, debug_id)
        raise error
    return _json(response) if response.content else {}


def create_order(body: dict, request_id: str) -> dict:
    return _call("POST", "/v2/checkout/orders", request_id, body)


def get_order(paypal_order_id: str) -> dict:
    return _call("GET", f"/v2/checkout/orders/{paypal_order_id}")


def authorize_order(paypal_order_id: str, request_id: str) -> dict:
    return _call("POST", f"/v2/checkout/orders/{paypal_order_id}/authorize", request_id, {})


def void_authorization(authorization_id: str, request_id: str) -> None:
    _call("POST", f"/v2/payments/authorizations/{authorization_id}/void", request_id)


def capture_authorization(authorization_id: str, amount: Decimal, request_id: str) -> dict:
    """Takes the held money. final_capture closes the authorisation, so it can't be charged twice."""
    body = {"amount": {"currency_code": "GBP", "value": f"{amount:.2f}"}, "final_capture": True}
    return _call("POST", f"/v2/payments/authorizations/{authorization_id}/capture", request_id, body)


def refund_capture(capture_id: str, request_id: str) -> dict:
    """Refunds everything taken by the capture that hasn't been refunded yet (no amount = the rest)."""
    return _call("POST", f"/v2/payments/captures/{capture_id}/refund", request_id, {})


def get_capture(capture_id: str) -> dict:
    return _call("GET", f"/v2/payments/captures/{capture_id}")
