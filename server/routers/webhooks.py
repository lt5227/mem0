import secrets
import uuid
from datetime import datetime

from auth import require_admin
from db import get_db
from fastapi import APIRouter, Depends, HTTPException, Query
from models import WebhookDelivery, WebhookSubscription
from pydantic import BaseModel, Field, HttpUrl, field_validator
from schemas import MessageResponse
from sqlalchemy import desc, select
from sqlalchemy.orm import Session
from webhook_dispatch import WEBHOOK_EVENTS, test_webhook

router = APIRouter(prefix="/webhooks", tags=["webhooks"])


class WebhookBase(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    url: HttpUrl
    events: list[str] = Field(min_length=1)
    active: bool = True

    @field_validator("events")
    @classmethod
    def validate_events(cls, values: list[str]) -> list[str]:
        unique = list(dict.fromkeys(values))
        unknown = sorted(set(unique) - set(WEBHOOK_EVENTS))
        if unknown:
            raise ValueError(f"Unsupported webhook events: {', '.join(unknown)}")
        return unique


class WebhookCreate(WebhookBase):
    pass


class WebhookUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    url: HttpUrl | None = None
    events: list[str] | None = None
    active: bool | None = None

    @field_validator("events")
    @classmethod
    def validate_events(cls, values: list[str] | None) -> list[str] | None:
        if values is None:
            return values
        if not values:
            raise ValueError("Select at least one webhook event.")
        unique = list(dict.fromkeys(values))
        unknown = sorted(set(unique) - set(WEBHOOK_EVENTS))
        if unknown:
            raise ValueError(f"Unsupported webhook events: {', '.join(unknown)}")
        return unique


class WebhookItem(BaseModel):
    id: uuid.UUID
    name: str
    url: str
    events: list[str]
    active: bool
    secret_hint: str
    created_at: datetime
    updated_at: datetime


class WebhookCreated(WebhookItem):
    signing_secret: str


class DeliveryItem(BaseModel):
    id: uuid.UUID
    webhook_id: uuid.UUID
    webhook_name: str
    event_id: uuid.UUID
    event_type: str
    status: str
    attempts: int
    response_status: int | None
    last_error: str | None
    created_at: datetime
    delivered_at: datetime | None


def _serialize(subscription: WebhookSubscription) -> WebhookItem:
    return WebhookItem(
        id=subscription.id,
        name=subscription.name,
        url=subscription.url,
        events=list(subscription.events or []),
        active=subscription.active,
        secret_hint=f"{subscription.signing_secret[:8]}…",
        created_at=subscription.created_at,
        updated_at=subscription.updated_at,
    )


@router.get("")
def list_webhooks(_auth=Depends(require_admin), db: Session = Depends(get_db)):
    subscriptions = db.scalars(select(WebhookSubscription).order_by(WebhookSubscription.name)).all()
    return {"items": [_serialize(item) for item in subscriptions], "supported_events": list(WEBHOOK_EVENTS)}


@router.post("", response_model=WebhookCreated, status_code=201)
def create_webhook(body: WebhookCreate, _auth=Depends(require_admin), db: Session = Depends(get_db)):
    secret = f"whsec_{secrets.token_urlsafe(32)}"
    subscription = WebhookSubscription(
        name=body.name.strip(),
        url=str(body.url),
        events=body.events,
        active=body.active,
        signing_secret=secret,
    )
    db.add(subscription)
    db.commit()
    db.refresh(subscription)
    return WebhookCreated(**_serialize(subscription).model_dump(), signing_secret=secret)


@router.put("/{webhook_id}", response_model=WebhookItem)
def update_webhook(
    webhook_id: uuid.UUID,
    body: WebhookUpdate,
    _auth=Depends(require_admin),
    db: Session = Depends(get_db),
):
    subscription = db.get(WebhookSubscription, webhook_id)
    if subscription is None:
        raise HTTPException(status_code=404, detail="Webhook not found.")
    values = body.model_dump(exclude_unset=True)
    if "url" in values:
        values["url"] = str(values["url"])
    for key, value in values.items():
        setattr(subscription, key, value)
    db.commit()
    db.refresh(subscription)
    return _serialize(subscription)


@router.delete("/{webhook_id}", response_model=MessageResponse)
def delete_webhook(webhook_id: uuid.UUID, _auth=Depends(require_admin), db: Session = Depends(get_db)):
    subscription = db.get(WebhookSubscription, webhook_id)
    if subscription is None:
        raise HTTPException(status_code=404, detail="Webhook not found.")
    db.delete(subscription)
    db.commit()
    return MessageResponse(message="Webhook deleted")


@router.post("/{webhook_id}/rotate-secret")
def rotate_webhook_secret(webhook_id: uuid.UUID, _auth=Depends(require_admin), db: Session = Depends(get_db)):
    subscription = db.get(WebhookSubscription, webhook_id)
    if subscription is None:
        raise HTTPException(status_code=404, detail="Webhook not found.")
    subscription.signing_secret = f"whsec_{secrets.token_urlsafe(32)}"
    db.commit()
    return {"signing_secret": subscription.signing_secret}


@router.post("/{webhook_id}/test")
async def send_test_webhook(webhook_id: uuid.UUID, _auth=Depends(require_admin), db: Session = Depends(get_db)):
    subscription = db.get(WebhookSubscription, webhook_id)
    if subscription is None:
        raise HTTPException(status_code=404, detail="Webhook not found.")
    return await test_webhook(subscription)


@router.get("/deliveries/recent", response_model=list[DeliveryItem])
def recent_deliveries(
    limit: int = Query(30, ge=1, le=200),
    _auth=Depends(require_admin),
    db: Session = Depends(get_db),
):
    rows = db.execute(
        select(WebhookDelivery, WebhookSubscription.name)
        .join(WebhookSubscription, WebhookDelivery.webhook_id == WebhookSubscription.id)
        .order_by(desc(WebhookDelivery.created_at))
        .limit(limit)
    ).all()
    return [
        DeliveryItem(
            id=delivery.id,
            webhook_id=delivery.webhook_id,
            webhook_name=name,
            event_id=delivery.event_id,
            event_type=delivery.event_type,
            status=delivery.status,
            attempts=delivery.attempts,
            response_status=delivery.response_status,
            last_error=delivery.last_error,
            created_at=delivery.created_at,
            delivered_at=delivery.delivered_at,
        )
        for delivery, name in rows
    ]
