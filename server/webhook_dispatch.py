"""Signed, retrying webhook delivery for the self-hosted server."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import time
import uuid
from datetime import datetime, timezone
from typing import Any

import httpx
from db import SessionLocal
from models import WebhookDelivery, WebhookSubscription
from sqlalchemy import select

WEBHOOK_EVENTS = (
    "memory.created",
    "memory.updated",
    "memory.deleted",
    "memory.searched",
)
MAX_ATTEMPTS = 3
REQUEST_TIMEOUT_SECONDS = 10.0


def signature_for(secret: str, timestamp: int, body: bytes) -> str:
    signed_payload = f"{timestamp}.".encode() + body
    digest = hmac.new(secret.encode(), signed_payload, hashlib.sha256).hexdigest()
    return f"t={timestamp},v1={digest}"


def _active_subscriptions(event_type: str) -> list[WebhookSubscription]:
    session = SessionLocal()
    try:
        subscriptions = session.scalars(
            select(WebhookSubscription).where(WebhookSubscription.active.is_(True))
        ).all()
        return [subscription for subscription in subscriptions if event_type in (subscription.events or [])]
    except Exception:
        logging.exception("Failed to load webhook subscriptions")
        return []
    finally:
        session.close()


def _create_delivery(webhook_id: uuid.UUID, event_id: uuid.UUID, event_type: str) -> uuid.UUID | None:
    session = SessionLocal()
    try:
        delivery = WebhookDelivery(webhook_id=webhook_id, event_id=event_id, event_type=event_type)
        session.add(delivery)
        session.commit()
        session.refresh(delivery)
        return delivery.id
    except Exception:
        session.rollback()
        logging.exception("Failed to create webhook delivery record")
        return None
    finally:
        session.close()


def _finish_delivery(
    delivery_id: uuid.UUID | None,
    *,
    status: str,
    attempts: int,
    response_status: int | None,
    last_error: str | None,
) -> None:
    if delivery_id is None:
        return
    session = SessionLocal()
    try:
        delivery = session.get(WebhookDelivery, delivery_id)
        if delivery is None:
            return
        delivery.status = status
        delivery.attempts = attempts
        delivery.response_status = response_status
        delivery.last_error = last_error[:2000] if last_error else None
        delivery.delivered_at = datetime.now(timezone.utc) if status == "delivered" else None
        session.commit()
    except Exception:
        session.rollback()
        logging.exception("Failed to update webhook delivery record")
    finally:
        session.close()


async def _deliver(
    subscription: WebhookSubscription,
    event_id: uuid.UUID,
    event_type: str,
    body: bytes,
) -> dict[str, Any]:
    delivery_id = _create_delivery(subscription.id, event_id, event_type)
    last_error: str | None = None
    response_status: int | None = None
    attempts = 0

    async with httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS, follow_redirects=False) as client:
        for attempt in range(1, MAX_ATTEMPTS + 1):
            attempts = attempt
            timestamp = int(time.time())
            try:
                response = await client.post(
                    subscription.url,
                    content=body,
                    headers={
                        "Content-Type": "application/json",
                        "User-Agent": "mem0-self-hosted-webhooks/1.0",
                        "X-Mem0-Event": event_type,
                        "X-Mem0-Event-ID": str(event_id),
                        "X-Mem0-Signature": signature_for(subscription.signing_secret, timestamp, body),
                    },
                )
                response_status = response.status_code
                if 200 <= response.status_code < 300:
                    _finish_delivery(
                        delivery_id,
                        status="delivered",
                        attempts=attempts,
                        response_status=response_status,
                        last_error=None,
                    )
                    return {"status": "delivered", "response_status": response_status, "attempts": attempts}
                last_error = f"Endpoint returned HTTP {response.status_code}: {response.text[:500]}"
            except Exception as exc:
                last_error = str(exc)
            if attempt < MAX_ATTEMPTS:
                await asyncio.sleep(2 ** (attempt - 1))

    _finish_delivery(
        delivery_id,
        status="failed",
        attempts=attempts,
        response_status=response_status,
        last_error=last_error,
    )
    return {
        "status": "failed",
        "response_status": response_status,
        "attempts": attempts,
        "error": last_error,
    }


async def dispatch_webhook_event(event_type: str, data: dict[str, Any]) -> None:
    if event_type not in WEBHOOK_EVENTS:
        return
    event_id = uuid.uuid4()
    envelope = {
        "id": str(event_id),
        "type": event_type,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "data": data,
    }
    body = json.dumps(envelope, ensure_ascii=False, separators=(",", ":"), default=str).encode()
    subscriptions = _active_subscriptions(event_type)
    if subscriptions:
        await asyncio.gather(
            *[_deliver(subscription, event_id, event_type, body) for subscription in subscriptions],
            return_exceptions=True,
        )


async def test_webhook(subscription: WebhookSubscription) -> dict[str, Any]:
    event_id = uuid.uuid4()
    envelope = {
        "id": str(event_id),
        "type": "webhook.test",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "data": {"message": "Mem0 webhook test delivery"},
    }
    body = json.dumps(envelope, ensure_ascii=False, separators=(",", ":")).encode()
    return await _deliver(subscription, event_id, "webhook.test", body)
