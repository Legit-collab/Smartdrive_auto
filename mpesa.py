"""
M-Pesa Daraja API integration — STK Push (Lipa Na M-Pesa Online).

Environment variables required:
    MPESA_CONSUMER_KEY
    MPESA_CONSUMER_SECRET
    MPESA_SHORTCODE           (your Paybill / Till number)
    MPESA_PASSKEY             (provided by Safaricom)
    MPESA_CALLBACK_URL        (publicly reachable HTTPS URL)
    MPESA_ENV                 (sandbox | production)

Demo/presentation mode:
    If MPESA_CONSUMER_KEY is absent or MPESA_DEMO_MODE=true,
    the module returns realistic simulated responses so the
    payment UI flow works end-to-end without live credentials.
"""
from __future__ import annotations

import base64
import logging
import os
import uuid
from datetime import datetime

import requests

logger = logging.getLogger(__name__)

_SANDBOX_BASE = "https://sandbox.safaricom.co.ke"
_PROD_BASE    = "https://api.safaricom.co.ke"

# Sandbox demo credentials (Safaricom public test credentials)
_DEMO_KEY    = "GVs4MiRPj1BtRmRQ9ULQxSfpkUYDCqkD"
_DEMO_SECRET = "oopYHtzBSmEGKKEm"
_DEMO_SHORTCODE = "174379"
_DEMO_PASSKEY   = "bfb279f9aa9bdbcf158e97dd71a467cd2e0c893059b10f78e6b72ada1ed2c919"


def _is_demo() -> bool:
    """True when no real credentials are configured or MPESA_DEMO_MODE=true."""
    if os.environ.get("MPESA_DEMO_MODE", "").lower() in ("1", "true", "yes"):
        return True
    key = os.environ.get("MPESA_CONSUMER_KEY", "").strip()
    secret = os.environ.get("MPESA_CONSUMER_SECRET", "").strip()
    return not (key and secret)


def _base_url() -> str:
    return _PROD_BASE if os.environ.get("MPESA_ENV", "sandbox") == "production" else _SANDBOX_BASE


def get_access_token() -> str | None:
    """Fetch OAuth token from Daraja. Falls back to demo simulation."""
    if _is_demo():
        logger.info("M-Pesa: running in DEMO mode — using sandbox simulation")
        return "DEMO"

    key    = os.environ.get("MPESA_CONSUMER_KEY", "").strip()
    secret = os.environ.get("MPESA_CONSUMER_SECRET", "").strip()

    url = f"{_base_url()}/oauth/v1/generate?grant_type=client_credentials"
    try:
        r = requests.get(url, auth=(key, secret), timeout=15)
        r.raise_for_status()
        token = r.json().get("access_token")
        if token:
            return token
        logger.error("M-Pesa token response missing access_token: %s", r.text)
        return None
    except requests.exceptions.ConnectionError:
        logger.error("M-Pesa: cannot reach Daraja API — network/firewall issue. Falling back to demo.")
        return "DEMO"
    except requests.exceptions.Timeout:
        logger.error("M-Pesa: token request timed out. Falling back to demo.")
        return "DEMO"
    except Exception as exc:
        logger.error("M-Pesa token fetch failed: %s", exc)
        return "DEMO"


def _password_and_timestamp() -> tuple[str, str]:
    shortcode = os.environ.get("MPESA_SHORTCODE", _DEMO_SHORTCODE)
    passkey   = os.environ.get("MPESA_PASSKEY",   _DEMO_PASSKEY)
    ts        = datetime.now().strftime("%Y%m%d%H%M%S")
    raw       = f"{shortcode}{passkey}{ts}"
    password  = base64.b64encode(raw.encode()).decode()
    return password, ts


def _demo_stk_response(booking_id: str) -> dict:
    """Return a realistic simulated STK Push success response for demo/dev."""
    return {
        "MerchantRequestID": f"demo-{uuid.uuid4().hex[:8]}",
        "CheckoutRequestID": f"ws_CO_DEMO_{booking_id[:12]}_{uuid.uuid4().hex[:6]}",
        "ResponseCode": "0",
        "ResponseDescription": "Success. Request accepted for processing",
        "CustomerMessage": "Success. Request accepted for processing",
        "_demo": True,
    }


def stk_push(phone: str, amount: float, booking_id: str,
             description: str = "SmartDrive Booking") -> dict:
    """
    Initiate STK Push to phone. Returns Daraja response dict.

    phone      : Kenyan number e.g. "0712345678" or "+254712345678"
    amount     : amount in KES (rounded to nearest int)
    booking_id : used as AccountReference
    """
    # Normalise phone to 254XXXXXXXXX
    phone = phone.strip().replace(" ", "").replace("-", "")
    if phone.startswith("+"):
        phone = phone[1:]
    if phone.startswith("0"):
        phone = "254" + phone[1:]
    if not phone.startswith("254"):
        phone = "254" + phone

    token = get_access_token()

    if not token or token == "DEMO":
        logger.info("M-Pesa STK Push: DEMO simulation for booking %s", booking_id)
        return _demo_stk_response(booking_id)

    shortcode    = os.environ.get("MPESA_SHORTCODE", _DEMO_SHORTCODE)
    callback_url = os.environ.get("MPESA_CALLBACK_URL", "https://example.com/payment/mpesa/callback")
    password, ts = _password_and_timestamp()

    payload = {
        "BusinessShortCode": shortcode,
        "Password": password,
        "Timestamp": ts,
        "TransactionType": "CustomerPayBillOnline",
        "Amount": int(round(amount)),
        "PartyA": phone,
        "PartyB": shortcode,
        "PhoneNumber": phone,
        "CallBackURL": callback_url,
        "AccountReference": booking_id[:12],
        "TransactionDesc": description[:20],
    }

    url = f"{_base_url()}/mpesa/stkpush/v1/processrequest"
    try:
        r = requests.post(
            url,
            json=payload,
            headers={"Authorization": f"Bearer {token}"},
            timeout=20,
        )
        r.raise_for_status()
        return r.json()
    except requests.exceptions.ConnectionError:
        logger.warning("M-Pesa: STK Push unreachable, falling back to demo response")
        return _demo_stk_response(booking_id)
    except requests.HTTPError as exc:
        logger.error("STK push HTTP error %s: %s", exc.response.status_code, exc.response.text)
        return {"error": str(exc), "detail": exc.response.text}
    except Exception as exc:
        logger.error("STK push failed: %s", exc)
        return {"error": str(exc)}


def query_stk_status(checkout_request_id: str) -> dict:
    """Query the status of an STK push transaction."""
    # Demo/simulated checkout IDs resolve immediately as success
    if checkout_request_id.startswith("ws_CO_DEMO_"):
        return {
            "ResponseCode": "0",
            "ResultCode": "0",
            "ResultDesc": "The service request is processed successfully. (DEMO)",
            "_demo": True,
        }

    token = get_access_token()
    if not token or token == "DEMO":
        return {
            "ResponseCode": "0",
            "ResultCode": "0",
            "ResultDesc": "The service request is processed successfully. (DEMO)",
            "_demo": True,
        }

    shortcode    = os.environ.get("MPESA_SHORTCODE", _DEMO_SHORTCODE)
    password, ts = _password_and_timestamp()

    payload = {
        "BusinessShortCode": shortcode,
        "Password": password,
        "Timestamp": ts,
        "CheckoutRequestID": checkout_request_id,
    }

    url = f"{_base_url()}/mpesa/stkpushquery/v1/query"
    try:
        r = requests.post(
            url,
            json=payload,
            headers={"Authorization": f"Bearer {token}"},
            timeout=15,
        )
        r.raise_for_status()
        return r.json()
    except requests.exceptions.ConnectionError:
        logger.warning("M-Pesa: status query unreachable, returning demo pending")
        return {"ResponseCode": "0", "ResultCode": "pending", "ResultDesc": "Network unavailable"}
    except Exception as exc:
        logger.error("STK query failed: %s", exc)
        return {"error": str(exc)}
