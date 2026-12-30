"""Dream settings, kept in the ``settings`` table so they apply without a restart."""

import json
import os
from datetime import datetime, timezone
from typing import Any, Literal

import db
from models import Settings
from pydantic import BaseModel, ConfigDict, Field

SETTINGS_KEY = "dream_config"


def _default_mode() -> str:
    mode = os.environ.get("MEM0_DREAM_MODE", "review").strip().lower()
    return mode if mode in {"off", "review", "auto"} else "review"


class SynthesisConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    interval_days: int = Field(7, ge=1, le=90)
    min_memories: int = Field(20, ge=5, le=500)
    # Synthesis reads only memories created after this moment. Set when it is enabled.
    since: str | None = None


class DreamConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # off: judge nothing. review: record decisions for a person to approve.
    # auto: also apply the ones that reach min_confidence.
    mode: Literal["off", "review", "auto"] = Field(default_factory=_default_mode)
    supersede: bool = True
    merge: bool = True
    correct: bool = True
    expire: bool = True
    # Ask the model to confirm each proposal in a second call that sees only that pair.
    second_look: bool = True
    min_confidence: float = Field(0.8, ge=0, le=1)
    candidate_floor: float = Field(0.6, ge=0, le=1)
    candidate_limit: int = Field(8, ge=1, le=20)
    volatile_days: int = Field(14, ge=1, le=365)
    sweep_minutes: int = Field(60, ge=5, le=10080)
    concurrency: int = Field(2, ge=1, le=8)
    # Reasoning models spend this budget before they answer; too little gives empty answers.
    max_output_tokens: int = Field(16000, ge=1000, le=128000)
    synthesis: SynthesisConfig = Field(default_factory=SynthesisConfig)
    # The sweep leaves memories created before this moment to an explicit backfill.
    since: str | None = None


def _stored() -> dict[str, Any]:
    with db.SessionLocal() as session:
        row = session.get(Settings, SETTINGS_KEY)
        return json.loads(row.value) if row else {}


def load_config() -> DreamConfig:
    return DreamConfig(**_stored())


def save_config(changes: dict[str, Any]) -> DreamConfig:
    """Validate and store changes. Settings that were never changed keep following the defaults."""
    stored = _stored()
    synthesis = {**stored.get("synthesis", {}), **(changes.get("synthesis") or {})}
    now = datetime.now(timezone.utc).isoformat()
    if synthesis.get("enabled") and not DreamConfig(**stored).synthesis.enabled:
        synthesis["since"] = (changes.get("synthesis") or {}).get("since") or now
    values = {**stored, **changes, "synthesis": synthesis}
    values["since"] = values.get("since") or now
    config = DreamConfig(**values)
    accepted = config.model_dump(mode="json", exclude_unset=True)
    with db.SessionLocal() as session:
        session.merge(Settings(key=SETTINGS_KEY, value=json.dumps(accepted)))
        session.commit()
    return config
